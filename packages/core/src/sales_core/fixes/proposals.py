from collections.abc import Sequence
from dataclasses import dataclass

from sales_core.db.models import FailureType
from sales_core.fixes.case import DocumentEdit, ReviewCase
from sales_core.fixes.regression import RegressionExample, example_path

ENGINEERING_WORK: dict[FailureType, tuple[str, str]] = {
    FailureType.RETRIEVAL_MISS: (
        "retrieval miss",
        "The knowledge base holds the answer, and retrieval did not return it. "
        "The work is in chunking, query rewriting, or question variants.",
    ),
    FailureType.GENERATION_ERROR: (
        "generation error",
        "Retrieval returned correct content, and the model still answered wrongly. "
        "The work is in the prompt or the model.",
    ),
    FailureType.OUT_OF_SCOPE: (
        "out of scope",
        "The agent answered a question that it must refuse. "
        "The work is in the prompt or a guardrail.",
    ),
}


@dataclass(frozen=True)
class Proposal:
    title: str
    body: str


def case_marker(case: ReviewCase) -> str:
    return f"<!-- review-case:{case.run_id} -->"


def fix_branch(case: ReviewCase) -> str:
    return f"kb-fix/{case.run_id}-r{case.revision}"


def _confirmed(case: ReviewCase) -> str:
    if case.simulated_review:
        return (
            "A simulated review (the traffic simulator wrote it from the planted-failure list, "
            "no person reviewed the answer) marked"
        )
    return "A reviewer confirmed"


def _trace(case: ReviewCase) -> str:
    return case.trace_url or f"not recorded, tracing was off. The run is `{case.run_id}`"


def _short(case: ReviewCase) -> str:
    return str(case.run_id)[:8]


def _quoted(text: str | None) -> str:
    if not text:
        return "> (none)"
    return "\n".join(f"> {line}" for line in text.splitlines())


def edit_proposal(case: ReviewCase, edit: DocumentEdit, example: RegressionExample) -> Proposal:
    body = f"""{case_marker(case)}
{_confirmed(case)} that an answer was wrong because this document is wrong (failure type B, content error). This pull request holds the smallest edit that makes the document agree with the reviewer's correction. An LLM drafted the edit from the correction alone. A person reviews and merges it. The bot never merges.

- Trace: {_trace(case)}
- Document: `{edit.doc_id}`

## Reviewer's correction

{_quoted(case.correction)}

## The edit

Before:

{_quoted(edit.old_text)}

After:

{_quoted(edit.new_text)}

## Also in this pull request

`{example_path(example)}` adds this case to the regression examples.

## After the merge

1. Update the local checkout to `main` and run `make reindex`.
2. Run `make loop`. It marks the case approved, marks it indexed once the index holds the corrected sentence, asks the question again, and records the case as verified or returns it to the reviewer.
"""
    return Proposal(f"Correct {edit.doc_id} from review case {_short(case)}", body)


def ticket_proposal(case: ReviewCase) -> Proposal:
    name, work = ENGINEERING_WORK[case.failure_type]
    sources = ", ".join(f"`{doc_id}`" for doc_id in case.cited_doc_ids) or "none recorded"
    body = f"""{case_marker(case)}
{_confirmed(case)} that an answer was wrong (failure type {case.failure_type.value}, {name}). {work} The knowledge base does not change for this case.

- Trace: {_trace(case)}
- Expected document: {f"`{case.expected_doc}`" if case.expected_doc else "not given"}
- Sources the answer retrieved: {sources}

## Reviewer's correction

{_quoted(case.correction)}

The customer's message and the agent's answer are in the trace and in the admin console. A regression example for this case goes to `evals/regression/` in a separate pull request.
"""
    return Proposal(f"Review case {_short(case)}: {name} (type {case.failure_type.value})", body)


def regression_proposal(cases: Sequence[ReviewCase]) -> Proposal:
    rows = "\n".join(
        f"| `R-{case.run_id}` | {case.failure_type.value} "
        f"| {'simulator' if case.simulated_review else 'person'} | {_trace(case)} |"
        for case in cases
    )
    body = f"""Each file adds one reviewer-confirmed wrong answer to the regression examples in `evals/regression/`. The question in each file is a rewritten, standalone phrasing. It is not the customer's message. The answer is the reviewer's correction.

| Example | Failure type | Reviewed by | Trace |
| --- | --- | --- | --- |
{rows}

A new example does not gate CI until `make eval-retrieval-baseline` pins it, so this pull request cannot turn the retrieval gate red before the fix is live.
"""
    count = len(cases)
    return Proposal(f"Add {count} regression example{'s' if count != 1 else ''} from review", body)
