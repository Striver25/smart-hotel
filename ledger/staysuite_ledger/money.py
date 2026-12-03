from decimal import Decimal, InvalidOperation


def naira(kobo: int) -> str:
    sign = "-" if kobo < 0 else ""
    kobo = abs(kobo)
    return f"{sign}₦{kobo // 100:,}.{kobo % 100:02d}"


def to_kobo(text: str) -> int:
    """'130,000' or '130000.50' -> kobo. Only positive amounts; the caller decides the sign."""
    cleaned = str(text).replace(",", "").replace("₦", "").strip()
    try:
        value = Decimal(cleaned)
    except InvalidOperation as e:
        raise ValueError(f"not an amount: {text!r}") from e
    if value <= 0:
        raise ValueError("amount must be greater than zero")
    return int((value * 100).quantize(Decimal("1")))


def parse_kobo(text, *, allow_zero: bool = True, allow_negative: bool = False) -> int:
    """Amount from a form, spreadsheet or CSV cell: '1,250.50', '(300.00)', '-300', '' -> kobo."""
    if text is None:
        return 0
    if isinstance(text, (int, float, Decimal)) and not isinstance(text, bool):
        value = Decimal(str(text))
    else:
        cleaned = str(text).replace(",", "").replace("₦", "").replace("NGN", "").strip()
        if cleaned in ("", "-"):
            return 0
        neg = cleaned.startswith("(") and cleaned.endswith(")")
        cleaned = cleaned.strip("()")
        try:
            value = Decimal(cleaned)
        except InvalidOperation as e:
            raise ValueError(f"not an amount: {text!r}") from e
        value = -value if neg else value
    k = int((value * 100).quantize(Decimal("1")))
    if k < 0 and not allow_negative:
        raise ValueError("amount cannot be negative")
    if k == 0 and not allow_zero:
        raise ValueError("amount must be greater than zero")
    return k


def plain(kobo: int) -> str:
    """Kobo as a plain decimal for CSV/Excel: 125050 -> '1250.50'."""
    sign = "-" if kobo < 0 else ""
    kobo = abs(kobo)
    return f"{sign}{kobo // 100}.{kobo % 100:02d}"
