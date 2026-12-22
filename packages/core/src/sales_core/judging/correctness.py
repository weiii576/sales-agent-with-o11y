import hashlib
from dataclasses import dataclass

from sales_core.feedback.signals import JudgedBy
from sales_core.judging import prompts
from sales_core.judging.judges import JudgeModel, parse_judge_output

ANSWER_CORRECTNESS = """你是電商客服的品質評審。你會看到一個問題、審核者寫的正確答案，以及客服的回覆。

# 只判斷一件事
客服的回覆，是否把正確答案裡的事實告訴了顧客，而且沒有和正確答案矛盾？

# 通過（pass）
- 回覆講出了正確答案的關鍵事實（數字、期限、金額、條件、可不可以）。換句話說、摘要、把 12 個月說成一年都算。
- 回覆另外補充了和正確答案不衝突的資訊。

# 不通過（fail）
- 回覆的數字、期限、金額、條件，或可不可以的結論，和正確答案不同。
- 回覆表示沒有這項資訊、查不到，或沒有回答這個問題。
- 回覆漏掉了正確答案裡回答這個問題所必需的事實。

# 注意
- 只以審核者的正確答案為準，不要用你自己的常識判斷。
- 引用編號（例如 [K1]）不影響判斷。
- 不通過時，reason 指出哪一點和正確答案不同或缺少。通過時，reason 簡短說明哪一點相符。"""

SYSTEM_PROMPT = f"{ANSWER_CORRECTNESS}\n\n{prompts.OUTPUT_FORMAT}"
_SECTIONS = ("問題", "審核者的正確答案", "客服的回覆")


@dataclass(frozen=True)
class CorrectnessVerdict:
    passed: bool
    reason: str
    judged_by: JudgedBy


def _user_prompt(question: str, correction: str, answer: str) -> str:
    return "\n\n".join(
        f"【{title}】\n{body}"
        for title, body in zip(_SECTIONS, (question, correction, answer), strict=True)
    )


def correctness_prompt_version() -> str:
    digest = hashlib.sha256()
    for part in (SYSTEM_PROMPT, _user_prompt("question", "correction", "answer")):
        digest.update(part.encode("utf-8"))
        digest.update(b"\x00")
    return digest.hexdigest()[:12]


def judge_correctness(
    model: JudgeModel, question: str, correction: str, answer: str
) -> CorrectnessVerdict:
    completion = model.complete(SYSTEM_PROMPT, _user_prompt(question, correction, answer))
    passed, reason = parse_judge_output(completion.text)
    return CorrectnessVerdict(passed, reason, JudgedBy(model.name, correctness_prompt_version()))
