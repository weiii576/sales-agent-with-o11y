import re
from functools import cache

from opencc import OpenCC

_PHONE = re.compile(
    r"(?<![0-9A-Za-z_-])"
    r"(?:\+\d{1,3}[\s-]?\d{1,4}(?:[\s-]?\d{2,4}){1,3}"
    r"|[0０][9９]\d{2}[\s-]?\d{3}[\s-]?\d{3}"
    r"|\([0０]\d{1,2}\)\s?\d{3,4}[\s-]?\d{4}"
    r"|[0０]\d{1,2}[\s-]?\d{3,4}[\s-]?\d{4})"
    r"(?!-?[0-9A-Za-z_])"
)
_EMAIL = re.compile(r"[0-9A-Za-z_.+-]+@[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)+")
MASKED_PHONE = "[電話已遮蔽]"
MASKED_EMAIL = "[email 已遮蔽]"


def mask_contact_details(text: str) -> str:
    return _PHONE.sub(MASKED_PHONE, _EMAIL.sub(MASKED_EMAIL, text))


@cache
def _converter() -> OpenCC:
    return OpenCC("s2t")


def _in_big5(character: str) -> bool:
    try:
        character.encode("big5")
    except UnicodeEncodeError:
        return False
    return True


@cache
def _traditional_character(character: str) -> str:
    if character.isascii() or _in_big5(character):
        return character
    return str(_converter().convert(character))


def to_traditional(text: str) -> str:
    return "".join(_traditional_character(character) for character in text)
