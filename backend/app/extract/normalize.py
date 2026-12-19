"""Turn printed values ("$1,234.50", "14/03/2026", "Acme Ltd.") into typed, comparable ones."""

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from dateutil import parser as dateparser

CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR", "৳": "BDT", "₩": "KRW"}
CURRENCY_WORDS = {"dollar": "USD", "euro": "EUR", "pound": "GBP", "rupee": "INR", "taka": "BDT", "yen": "JPY"}
ISO_CURRENCIES = {
    "USD", "EUR", "GBP", "JPY", "INR", "BDT", "AUD", "CAD", "CHF", "CNY", "SGD", "MYR", "AED", "SAR", "HKD",
    "NZD", "SEK", "NOK", "DKK", "PLN", "ZAR", "KRW", "THB", "IDR", "PHP", "VND", "PKR", "LKR", "NPR", "MXN",
    "BRL", "TRY", "EGP", "NGN", "KES",
}
COMPANY_SUFFIXES = {
    "ltd", "limited", "inc", "incorporated", "llc", "corp", "corporation", "co", "company", "plc", "gmbh",
    "sa", "ag", "bv", "pvt", "private", "pte", "sdn", "bhd", "llp",
}


def parse_amount(text: str | None) -> Decimal | None:
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    negative = s.startswith("(") and s.endswith(")") or s.startswith("-") or s.endswith("-")
    s = re.sub(r"[^\d.,]", "", s)
    if not s or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        # whichever separator comes last is the decimal separator
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        # "1,234" (thousands) vs "12,50" (decimal comma)
        s = s.replace(",", "") if len(tail) == 3 and head else head.replace(",", "") + "." + tail
    elif s.count(".") > 1:
        head, _, tail = s.rpartition(".")
        s = head.replace(".", "") + "." + tail if len(tail) != 3 else s.replace(".", "")
    try:
        value = Decimal(s)
    except InvalidOperation:
        return None
    return -value if negative else value


def parse_date(text: str | None, dayfirst: bool = True) -> date | None:
    if not text:
        return None
    s = str(text).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            return date.fromisoformat(s)
        except ValueError:
            return None
    try:
        return dateparser.parse(s, dayfirst=dayfirst, fuzzy=True).date()
    except (ValueError, OverflowError, TypeError):
        return None


def parse_currency(text: str | None) -> str | None:
    if not text:
        return None
    s = str(text).strip()
    up = s.upper()
    for code in re.findall(r"\b[A-Z]{3}\b", up):
        if code in ISO_CURRENCIES:
            return code
    for sym, code in CURRENCY_SYMBOLS.items():
        if sym in s:
            return code
    for word, code in CURRENCY_WORDS.items():
        if word in s.lower():
            return code
    return None


def norm_supplier(name: str | None) -> str | None:
    if not name:
        return None
    words = re.findall(r"[a-z0-9]+", name.lower())
    while words and words[-1] in COMPANY_SUFFIXES:
        words.pop()
    return " ".join(words) or None


def norm_invoice_number(num: str | None) -> str | None:
    if not num:
        return None
    s = re.sub(r"[^A-Za-z0-9]", "", str(num)).upper()
    s = re.sub(r"^(INVOICE|INV)?(NO|NUMBER)", "", s) if len(s) > 6 else s
    return s or None


def norm_text(s: str) -> str:
    """For substring grounding: lowercase, no whitespace (OCR often drops or adds spaces)."""
    return re.sub(r"\s+", "", s.lower())
