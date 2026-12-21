import pytest
from sales_core.index.chunks import MAX_SECTION_CHARACTERS, chunk_markdown, plan_chunks

WARRANTY = """# 耳機類產品保固

適用所有耳機。

## 保固期限

耳機類產品保固 12 個月。

## 申請方式

請準備發票。
"""


def test_each_section_becomes_a_chunk_that_carries_the_document_title() -> None:
    drafts = chunk_markdown("kb/policies/warranty-earphones.md", WARRANTY)

    assert [draft.content for draft in drafts] == [
        "耳機類產品保固\n適用所有耳機。",
        "耳機類產品保固｜保固期限\n耳機類產品保固 12 個月。",
        "耳機類產品保固｜申請方式\n請準備發票。",
    ]
    assert all(draft.embedded_text == draft.content for draft in drafts)


def test_a_section_longer_than_the_limit_is_split_between_paragraphs() -> None:
    paragraph = "保" * (MAX_SECTION_CHARACTERS // 2 + 10)
    text = f"# 標題\n\n## 段落\n\n{paragraph}\n\n{paragraph}\n"

    drafts = chunk_markdown("kb/long.md", text)

    assert [draft.content for draft in drafts] == [
        f"標題｜段落\n{paragraph}",
        f"標題｜段落\n{paragraph}",
    ]


def test_a_document_without_a_title_is_rejected() -> None:
    with pytest.raises(ValueError, match=r"kb/untitled\.md"):
        chunk_markdown("kb/untitled.md", "沒有標題的內容")


def test_identical_chunks_in_one_document_get_distinct_ids() -> None:
    paragraph = "保" * (MAX_SECTION_CHARACTERS // 2 + 10)
    drafts = chunk_markdown("kb/long.md", f"# 標題\n\n## 段落\n\n{paragraph}\n\n{paragraph}\n")

    planned = plan_chunks(drafts, "model-a")

    assert planned[0].content_hash == planned[1].content_hash
    assert planned[0].chunk_id != planned[1].chunk_id


def test_chunk_ids_are_stable_across_runs_and_change_with_the_embedding_model() -> None:
    drafts = chunk_markdown("kb/policies/warranty-earphones.md", WARRANTY)

    first = [chunk.chunk_id for chunk in plan_chunks(drafts, "model-a")]
    again = [chunk.chunk_id for chunk in plan_chunks(drafts, "model-a")]
    other_model = [chunk.chunk_id for chunk in plan_chunks(drafts, "model-b")]

    assert first == again
    assert set(first).isdisjoint(other_model)
