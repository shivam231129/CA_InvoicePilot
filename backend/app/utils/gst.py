"""GSTIN and invoice-number helpers."""

import re
from datetime import date

GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
GSTIN_SEARCH_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
# Said on a bill in place of a number. It is an answer, not a number that could not be read.
_NOT_GIVEN = (r"(?:NOT\s+(?:PROVIDED|AVAILABLE|APPLICABLE|REGISTERED|GIVEN)|UN-?\s?REGISTERED|ABSENT|URP|N\s?/\s?A|N\.A\.?|NA|NIL|NONE)"
              r"(?![A-Z0-9])")
NOT_GIVEN_RE = re.compile(rf"\W*{_NOT_GIVEN}\W*", re.IGNORECASE)
GSTIN_GIVEN_RE = re.compile(rf"\bGST\s?(?:IN|NO)\b(?![\W_]*{_NOT_GIVEN})", re.IGNORECASE)  # a label that is not "Not provided"
PAN_RE = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_check_digit(first14: str) -> str:
    total = 0
    for i, char in enumerate(first14):
        product = _CHARS.index(char) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _CHARS[(36 - total % 36) % 36]


def gstin_problem(gstin: str) -> str | None:
    if not GSTIN_RE.match(gstin):
        return "is not in the 15-character GSTIN format"
    if gstin_check_digit(gstin[:14]) != gstin[14]:
        return "fails the GSTIN check digit, so a character is probably misread"
    return None


def is_not_given(text: str | None) -> bool:
    return bool(text and NOT_GIVEN_RE.fullmatch(text))


def normalise_number(number: str | None) -> str:
    """INV/001-24 and inv 001 24 compare as equal."""
    return re.sub(r"[^A-Z0-9]", "", (number or "").upper())


_BILL_WORDS = re.compile(r"INV|INVOICE|BILL|BILLS")


def suggested_number(number: str) -> str | None:
    """The number without its likely misread characters (I/l/1 and O/0), or None when nothing looks wrong."""
    parts = re.split(r"([^A-Za-z0-9]+)", number)
    last = max((n for n, p in enumerate(parts) if p[:1].isalnum()), default=0)
    for n, part in enumerate(parts):
        others = part.replace("l", "")
        if others != part and re.search("[A-Z]", others) and others == others.upper():
            parts[n] = part = part.replace("l", "I")  # CCl, BlLL. Not Bill or sl, which are in small letters
        if n == last and re.fullmatch(r"[0-9O]+", part) and "O" in part and sum(c.isdigit() for c in part) >= 2:
            parts[n] = part.replace("O", "0")
        elif re.fullmatch(r"[A-Z10]+", part) and re.search("[10]", part):
            letters = part.replace("1", "I").replace("0", "O")
            # A digit is only suspicious in a word such as 1NV, or after two letters or more.
            if _BILL_WORDS.fullmatch(letters) or re.fullmatch(r"[A-Z]{2,}[10][A-Z]+", part):
                parts[n] = letters
    fixed = "".join(parts)
    return fixed if fixed != number else None


def financial_year(day: date) -> int:
    """Year in which the Indian financial year (April to March) starts."""
    return day.year if day.month >= 4 else day.year - 1


STATES = {
    "01": "jammu and kashmir", "02": "himachal pradesh", "03": "punjab", "04": "chandigarh",
    "05": "uttarakhand", "06": "haryana", "07": "delhi", "08": "rajasthan", "09": "uttar pradesh",
    "10": "bihar", "11": "sikkim", "12": "arunachal pradesh", "13": "nagaland", "14": "manipur",
    "15": "mizoram", "16": "tripura", "17": "meghalaya", "18": "assam", "19": "west bengal",
    "20": "jharkhand", "21": "odisha", "22": "chhattisgarh", "23": "madhya pradesh",
    "24": "gujarat", "25": "daman and diu", "26": "dadra and nagar haveli", "27": "maharashtra",
    "28": "andhra pradesh (old)", "29": "karnataka", "30": "goa", "31": "lakshadweep",
    "32": "kerala", "33": "tamil nadu", "34": "puducherry",
    "35": "andaman and nicobar islands", "36": "telangana", "37": "andhra pradesh", "38": "ladakh",
    "96": "other country", "97": "other territory",
}


def state_code(place: str | None) -> str | None:
    """State code from "29-Karnataka", "Karnataka (29)" or "Karnataka". None when unclear."""
    text = " ".join((place or "").lower().replace("&", " and ").split())
    codes = {c for c in re.findall(r"(?<!\d)\d{1,2}(?!\d)", text)}
    codes = {c.zfill(2) for c in codes} & STATES.keys()
    names = {code for code, name in STATES.items() if name in text}
    if len(codes) == 1 and (not names or codes <= names):
        return codes.pop()
    return names.pop() if len(names) == 1 and not codes else None
