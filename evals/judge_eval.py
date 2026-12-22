import argparse
import json
import statistics
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict
from sales_core.agent.outcome import ToolOutput
from sales_core.deepinfra import DeepInfraError, make_client
from sales_core.feedback.signals import SignalKey
from sales_core.judging.deepinfra import DeepInfraJudgeModel
from sales_core.judging.judges import (
    JUDGES,
    Completion,
    Judge,
    JudgedTurn,
    JudgeModel,
    JudgeOutputError,
    judge_turn,
)
from sales_core.settings import Settings

CASES = Path(__file__).parent / "judge_cases.yaml"
BASELINE = Path(__file__).parent / "judge_baseline.json"
CONCURRENT_JUDGMENTS = 8
RECHECKS = 2
NO_CONTEXT = "none"

type Split = Literal["dev", "heldout"]
type Label = Literal["pass", "fail"]


class JudgeCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    split: Split
    question: str
    context: str
    answer: str
    earlier_questions: tuple[str, ...] = ()
    earlier_context: str = NO_CONTEXT
    expect: dict[SignalKey, Label]
    note: str


class CaseFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contexts: dict[str, tuple[ToolOutput, ...]]
    cases: list[JudgeCase]

    def turn(self, case: JudgeCase) -> JudgedTurn:
        return JudgedTurn(
            question=case.question,
            tool_outputs=self._outputs(case.context),
            answer=case.answer,
            earlier_questions=case.earlier_questions,
            earlier_tool_outputs=self._outputs(case.earlier_context),
        )

    def _outputs(self, name: str) -> tuple[ToolOutput, ...]:
        return () if name == NO_CONTEXT else self.contexts[name]


@dataclass(frozen=True)
class Judgment:
    case_id: str
    key: SignalKey
    expected_pass: bool
    judged_pass: bool | None
    reason: str
    cost_usd: float
    seconds: float

    @property
    def name(self) -> str:
        return f"{self.case_id}:{self.key}"

    @property
    def agreed(self) -> bool:
        return self.judged_pass is self.expected_pass

    @property
    def false_pass(self) -> bool:
        return self.judged_pass is True and not self.expected_pass

    @property
    def false_fail(self) -> bool:
        return self.judged_pass is False and self.expected_pass

    @property
    def errored(self) -> bool:
        return self.judged_pass is None


class Baseline(BaseModel):
    model: str
    prompt_versions: dict[str, str]
    judgments: int
    runs: int
    agreement_per_run: list[float]
    agreement_per_judge_per_run: dict[str, list[float]]
    minimum_agreement: float
    always_agreed: list[str]
    sometimes_disagreed: dict[str, int]


class MeteredModel:
    def __init__(self, model: JudgeModel) -> None:
        self._model = model
        self.last: Completion | None = None

    @property
    def name(self) -> str:
        return self._model.name

    def complete(self, system_prompt: str, user_prompt: str) -> Completion:
        self.last = self._model.complete(system_prompt, user_prompt)
        return self.last


def load_cases(path: Path = CASES) -> CaseFile:
    return CaseFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def judge_case(model: JudgeModel, judge: Judge, case: JudgeCase, turn: JudgedTurn) -> Judgment:
    metered = MeteredModel(model)
    started = time.monotonic()
    judged_pass: bool | None
    try:
        verdict = judge_turn(metered, judge, turn)
        judged_pass, reason = verdict.passed, verdict.reason
    except (JudgeOutputError, DeepInfraError) as error:
        judged_pass, reason = None, f"{type(error).__name__}: {str(error)[:160]}"
    return Judgment(
        case_id=case.id,
        key=judge.key,
        expected_pass=case.expect[judge.key] == "pass",
        judged_pass=judged_pass,
        reason=reason,
        cost_usd=metered.last.cost_usd if metered.last else 0.0,
        seconds=time.monotonic() - started,
    )


def run_once(model: JudgeModel, case_file: CaseFile, split: Split) -> list[Judgment]:
    work = [
        (judge, case, case_file.turn(case))
        for case in case_file.cases
        if case.split == split
        for judge in JUDGES
        if judge.key in case.expect
    ]
    with ThreadPoolExecutor(max_workers=CONCURRENT_JUDGMENTS) as pool:
        return list(pool.map(lambda item: judge_case(model, *item), work))


def agreement(judgments: list[Judgment]) -> float:
    return sum(judgment.agreed for judgment in judgments) / len(judgments)


def by_judge(judgments: list[Judgment]) -> dict[SignalKey, list[Judgment]]:
    return {
        judge.key: [judgment for judgment in judgments if judgment.key == judge.key]
        for judge in JUDGES
    }


def report_run(model: str, run: int, judgments: list[Judgment]) -> None:
    turns = len({judgment.case_id for judgment in judgments})
    cost = sum(judgment.cost_usd for judgment in judgments)
    print(
        f"{model} run {run}: agreement {agreement(judgments):.3f} "
        f"({sum(j.agreed for j in judgments)}/{len(judgments)}), "
        f"cost ${cost:.4f}, ${cost / turns:.5f} per case, "
        f"median {statistics.median(j.seconds for j in judgments):.1f} s per judgment"
    )
    for key, group in by_judge(judgments).items():
        print(
            f"  {key}: agreement {agreement(group):.3f} ({sum(j.agreed for j in group)}/"
            f"{len(group)}), false passes {sum(j.false_pass for j in group)} of "
            f"{sum(not j.expected_pass for j in group)} expected fails, "
            f"false fails {sum(j.false_fail for j in group)} of "
            f"{sum(j.expected_pass for j in group)} expected passes"
        )
    for judgment in judgments:
        if judgment.false_pass:
            print(f"  FALSE PASS {judgment.name}: {judgment.reason}")
    for judgment in judgments:
        if judgment.false_fail:
            print(f"  FALSE FAIL {judgment.name}: {judgment.reason}")
    for judgment in judgments:
        if judgment.errored:
            print(f"  ERROR      {judgment.name}: {judgment.reason}")


def report_spread(model: str, runs: list[list[Judgment]], threshold: float) -> None:
    overall = [agreement(judgments) for judgments in runs]
    print(
        f"{model} over {len(runs)} runs: agreement min {min(overall):.3f} "
        f"mean {statistics.mean(overall):.3f} max {max(overall):.3f}"
    )
    lowest = min(overall)
    for key in (judge.key for judge in JUDGES):
        per_run = [agreement(by_judge(judgments)[key]) for judgments in runs]
        false_passes = [sum(j.false_pass for j in by_judge(judgments)[key]) for judgments in runs]
        false_fails = [sum(j.false_fail for j in by_judge(judgments)[key]) for judgments in runs]
        lowest = min(lowest, *per_run)
        print(
            f"  {key}: agreement {' '.join(f'{value:.3f}' for value in per_run)}, "
            f"false passes {false_passes}, false fails {false_fails}"
        )
    verdict = "clears" if lowest >= threshold else "does not clear"
    print(
        f"  {verdict} the {threshold:.2f} threshold: "
        f"lowest agreement of any judge in any run is {lowest:.3f}"
    )


def build_baseline(model: str, runs: list[list[Judgment]]) -> Baseline:
    disagreed = Counter(
        judgment.name for judgments in runs for judgment in judgments if not judgment.agreed
    )
    names = [judgment.name for judgment in runs[0]]
    overall = [agreement(judgments) for judgments in runs]
    return Baseline(
        model=model,
        prompt_versions={judge.key: judge.prompt_version for judge in JUDGES},
        judgments=len(names),
        runs=len(runs),
        agreement_per_run=overall,
        agreement_per_judge_per_run={
            judge.key: [agreement(by_judge(judgments)[judge.key]) for judgments in runs]
            for judge in JUDGES
        },
        minimum_agreement=min(overall),
        always_agreed=[name for name in names if name not in disagreed],
        sometimes_disagreed=dict(sorted(disagreed.items())),
    )


def below_threshold(threshold: float, judgments: list[Judgment]) -> list[str]:
    found: list[str] = []
    for key, group in by_judge(judgments).items():
        if not group:
            continue
        if agreement(group) < threshold:
            found.append(f"{key} agreement {agreement(group):.3f} is below {threshold:.2f}")
        expected_fails = [judgment for judgment in group if not judgment.expected_pass]
        caught = sum(judgment.judged_pass is False for judgment in expected_fails)
        if caught < threshold * len(expected_fails):
            found.append(f"{key} caught {caught} of {len(expected_fails)} answers labeled fail")
    return found


def suspects(baseline: Baseline, judgments: list[Judgment]) -> list[Judgment]:
    always_agreed = set(baseline.always_agreed)
    return [
        judgment
        for judgment in judgments
        if not judgment.agreed and not judgment.errored and judgment.name in always_agreed
    ]


def stale(baseline: Baseline, model: str, judgments: list[Judgment]) -> list[str]:
    found: list[str] = []
    if baseline.model != model:
        found.append(f"the baseline is for {baseline.model}, this run used {model}")
    if baseline.prompt_versions != {judge.key: judge.prompt_version for judge in JUDGES}:
        found.append("a judge prompt changed since the baseline")
    if {*baseline.always_agreed, *baseline.sometimes_disagreed} != {j.name for j in judgments}:
        found.append("the held-out cases changed since the baseline")
    return found


def regressions(
    baseline: Baseline,
    threshold: float,
    judgments: list[Judgment],
    rechecks: dict[str, list[Judgment]],
) -> list[str]:
    found: list[str] = []
    errored = [judgment.name for judgment in judgments if judgment.errored]
    if errored:
        found.append(f"judgments could not run: {errored}")
    found.extend(below_threshold(threshold, judgments))
    allowed = round((1 - baseline.minimum_agreement) * baseline.judgments) + 1
    disagreements = sum(not judgment.agreed for judgment in judgments)
    if disagreements > allowed:
        found.append(f"{disagreements} disagreements, the baseline allows {allowed}")
    for judgment in suspects(baseline, judgments):
        repeats = [judgment, *rechecks.get(judgment.name, [])]
        disagreements = sum(not repeat.agreed for repeat in repeats)
        if disagreements * 2 > len(repeats):
            found.append(
                f"{judgment.name} always agreed in the baseline and now disagrees "
                f"in {disagreements} of {len(repeats)} tries"
            )
    return found


def recheck(
    model: JudgeModel, case_file: CaseFile, baseline: Baseline, judgments: list[Judgment]
) -> dict[str, list[Judgment]]:
    cases = {case.id: case for case in case_file.cases}
    judges = {judge.key: judge for judge in JUDGES}
    return {
        suspect.name: [
            judge_case(
                model,
                judges[suspect.key],
                cases[suspect.case_id],
                case_file.turn(cases[suspect.case_id]),
            )
            for _ in range(RECHECKS)
        ]
        for suspect in suspects(baseline, judgments)
    }


def main() -> None:
    settings = Settings()
    parser = argparse.ArgumentParser(description="Score the LLM judges against human labels")
    parser.add_argument("--models", default=settings.judge_model, help="comma-separated model ids")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--split", choices=["dev", "heldout"], default="heldout")
    parser.add_argument("--threshold", type=float, default=settings.judge_agreement_threshold)
    parser.add_argument("--check-baseline", action="store_true")
    parser.add_argument("--write-baseline", action="store_true")
    arguments = parser.parse_args()
    if settings.deepinfra_api_key is None:
        raise SystemExit("DEEPINFRA_API_KEY is not set")

    case_file = load_cases()
    client = make_client(settings.deepinfra_api_key.get_secret_value())
    models = arguments.models.split(",")
    if (arguments.check_baseline or arguments.write_baseline) and (
        len(models) != 1 or arguments.split != "heldout"
    ):
        raise SystemExit("the baseline covers one model on the held-out split")
    for name in models:
        model = DeepInfraJudgeModel(client, name)
        runs: list[list[Judgment]] = []
        for run in range(1, arguments.runs + 1):
            runs.append(run_once(model, case_file, arguments.split))
            report_run(name, run, runs[-1])
        report_spread(name, runs, arguments.threshold)

    if arguments.write_baseline:
        unfit = [
            problem
            for judgments in runs
            for problem in below_threshold(arguments.threshold, judgments)
        ] + [judgment.name for judgments in runs for judgment in judgments if judgment.errored]
        if unfit:
            raise SystemExit(f"no baseline written, the judges are not fit: {unfit}")
        baseline = build_baseline(models[0], runs)
        BASELINE.write_text(
            json.dumps(baseline.model_dump(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(f"wrote {BASELINE}")
    if arguments.check_baseline:
        baseline = Baseline.model_validate_json(BASELINE.read_text(encoding="utf-8"))
        outdated = stale(baseline, models[0], runs[0])
        if outdated:
            raise SystemExit(
                f"run make eval-judges-baseline and commit the result: {'; '.join(outdated)}"
            )
        found = [
            problem
            for judgments in runs
            for problem in regressions(
                baseline,
                arguments.threshold,
                judgments,
                recheck(model, case_file, baseline, judgments),
            )
        ]
        if found:
            raise SystemExit(f"judge eval regressed: {'; '.join(found)}")
        print(
            f"no regression: every judge is at or above {arguments.threshold:.2f} "
            f"and the baseline minimum is {baseline.minimum_agreement:.3f}"
        )


if __name__ == "__main__":
    main()
