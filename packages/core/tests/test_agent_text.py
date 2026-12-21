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


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("電話0912345678", f"電話{MASKED_PHONE}"),
        ("0912345678請回電", f"{MASKED_PHONE}請回電"),
        ("我是王小明，電話0912-345-678，謝謝", f"我是王小明，電話{MASKED_PHONE}，謝謝"),
        ("市話02-2345-6789可以嗎", f"市話{MASKED_PHONE}可以嗎"),
        ("電話０９１２３４５６７８", f"電話{MASKED_PHONE}"),
    ],
)
def test_phone_numbers_touching_chinese_text_are_masked(text: str, masked: str) -> None:
    assert mask_contact_details(text) == masked


def test_email_after_chinese_text_is_masked_without_swallowing_the_text() -> None:
    masked = mask_contact_details("我的email是wang@example.com，麻煩了")

    assert masked == f"我的email是{MASKED_EMAIL}，麻煩了"


@pytest.mark.parametrize(
    "text",
    ["AX-200多少錢", "訂單編號20261221001", "售價3290元", "滿1500元免運", "AB-14 Pro 重 1.42 公斤"],
)
def test_product_and_order_numbers_touching_chinese_text_are_left_alone(text: str) -> None:
    assert mask_contact_details(text) == text
