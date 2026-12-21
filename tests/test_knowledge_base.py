import re
from pathlib import Path

import pytest
import yaml
from opencc import OpenCC
from sales_core.seed import load_product_seeds

REPO_ROOT = Path(__file__).resolve().parents[1]
KB_DOCUMENTS = sorted((REPO_ROOT / "kb").rglob("*.md"))
PRODUCT_PAGES = sorted((REPO_ROOT / "kb" / "products").glob("*.md"))
PLANTED = yaml.safe_load((REPO_ROOT / "sim" / "planted_failures.yaml").read_text(encoding="utf-8"))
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


@pytest.mark.parametrize("error", PLANTED["content_errors"], ids=lambda error: error["id"])
def test_planted_content_error_is_still_present_in_its_document(error: dict[str, str]) -> None:
    document = REPO_ROOT / error["doc_id"]

    assert error["kb_says"] in document.read_text(encoding="utf-8")


def test_planted_failure_ids_are_unique() -> None:
    ids = [item["id"] for group in PLANTED.values() for item in group]

    assert len(ids) == len(set(ids))


def test_simplified_detector_flags_simplified_forms_and_accepts_shared_characters() -> None:
    assert _simplified_only_characters("游泳时软件质量") == {"时", "软", "质"}
    assert _simplified_only_characters("台灣群組裡的了") == set()
