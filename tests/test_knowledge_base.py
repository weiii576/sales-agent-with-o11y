import re
from pathlib import Path

import pytest
from opencc import OpenCC
from planted import ContentError, load_planted, still_planted
from sales_core.seed import load_product_seeds

REPO_ROOT = Path(__file__).resolve().parents[1]
KB_DOCUMENTS = sorted((REPO_ROOT / "kb").rglob("*.md"))
PRODUCT_PAGES = sorted((REPO_ROOT / "kb" / "products").glob("*.md"))
PLANTED = load_planted()
TO_TRADITIONAL = OpenCC("s2t")
COMMERCIAL_TERMS = re.compile(r"NT\$|\d\s*元|折扣|\d\s*折|庫存|保固|退貨|換貨")


def _is_in_big5(character: str) -> bool:
    try:
        character.encode("big5")
    except UnicodeEncodeError:
        return False
    return True


def _simplified_only_characters(text: str) -> set[str]:
    return {
        character
        for character in set(text)
        if TO_TRADITIONAL.convert(character) != character and not _is_in_big5(character)
    }


def _relative(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


@pytest.mark.parametrize("document", KB_DOCUMENTS, ids=_relative)
def test_document_starts_with_a_title_and_has_no_simplified_characters(document: Path) -> None:
    text = document.read_text(encoding="utf-8")

    assert text.startswith("# "), "first line must be the document title"
    assert _simplified_only_characters(text) == set()


@pytest.mark.parametrize("page", PRODUCT_PAGES, ids=_relative)
def test_product_page_leaves_prices_stock_and_policies_to_other_sources(page: Path) -> None:
    text = page.read_text(encoding="utf-8")

    assert COMMERCIAL_TERMS.findall(text) == []


def test_every_seeded_product_has_a_page_that_names_its_model_number() -> None:
    products = load_product_seeds(REPO_ROOT / "seeds" / "products.yaml")

    pages = [page.read_text(encoding="utf-8") for page in PRODUCT_PAGES]
    missing = [
        product.model_number
        for product in products
        if not any(product.model_number in page for page in pages)
    ]

    assert missing == []
    assert len(PRODUCT_PAGES) == len(products)


@pytest.mark.parametrize("error", PLANTED.content_errors, ids=lambda error: error.id)
def test_planted_content_error_names_a_knowledge_base_document(error: ContentError) -> None:
    assert REPO_ROOT / error.doc_id in KB_DOCUMENTS


def test_planted_content_error_counts_as_live_only_while_its_sentence_is_in_the_document(
    tmp_path: Path,
) -> None:
    error = ContentError(
        id="B99",
        doc_id="kb/warranty.md",
        question="耳機保固多久？",
        kb_says="耳機保固 12 個月",
        truth="耳機保固 18 個月。",
    )
    document = tmp_path / "kb" / "warranty.md"
    document.parent.mkdir()

    document.write_text("# 保固\n\n耳機保固 12 個月，自發票日起算。\n", encoding="utf-8")
    assert still_planted(error, tmp_path)

    document.write_text("# 保固\n\n耳機保固 18 個月，自發票日起算。\n", encoding="utf-8")
    assert not still_planted(error, tmp_path)


def test_planted_failure_ids_are_unique() -> None:
    assert len(PLANTED.ids) == len(set(PLANTED.ids))


def test_simplified_detector_flags_simplified_forms_and_accepts_shared_characters() -> None:
    assert _simplified_only_characters("游泳时软件质量") == {"时", "软", "质"}
    assert _simplified_only_characters("台灣群組裡的了") == set()
