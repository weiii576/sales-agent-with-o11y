import pytest
from sales_core.agent.text import MASKED_EMAIL, MASKED_PHONE, mask_contact_details, to_traditional


@pytest.mark.parametrize(
    "phone",
    [
        "0912345678",
        "0912-345-678",
        "0912 345 678",
        "(02) 2345-6789",
        "02-23456789",
        "+886 912 345 678",
    ],
)
def test_phone_numbers_are_masked(phone: str) -> None:
    assert mask_contact_details(f"我的電話是 {phone}，請聯絡我") == (
        f"我的電話是 {MASKED_PHONE}，請聯絡我"
    )


def test_email_addresses_are_masked() -> None:
    masked = mask_contact_details("寄到 wang.xiaoming+work@mail.example.com.tw 就好")

    assert masked == f"寄到 {MASKED_EMAIL} 就好"


def test_contact_details_inside_tool_arguments_are_masked() -> None:
    masked = mask_contact_details('{"name": "王小明", "contact": "0987654321"}')

    assert masked == f'{{"name": "王小明", "contact": "{MASKED_PHONE}"}}'


@pytest.mark.parametrize(
    "text",
    [
        "訂單滿 1,500 元免運，活動到 2026-12-31 為止",
        "AX-200 售價 3290 元，電池 5000mAh",
        "run 019b2f4e-7c1a-7000-8000-123456789abc",
        "chunk 0234567890abcdef0234567890abcdef",
        "統一編號 12345678",
    ],
)
def test_prices_dates_and_identifiers_are_left_alone(text: str) -> None:
    assert mask_contact_details(text) == text


def test_simplified_only_characters_become_traditional() -> None:
    assert to_traditional("这个产品的保修说明") == "這個產品的保修說明"


@pytest.mark.parametrize(
    "text", ["台灣的群組與裡面的說明", "台北門市週日營業", "AX-200 降噪耳機 💡 ok"]
)
def test_valid_traditional_text_is_left_alone(text: str) -> None:
    assert to_traditional(text) == text
