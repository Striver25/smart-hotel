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
