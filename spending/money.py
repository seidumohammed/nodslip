"""Amounts are whole pesewas. 100 pesewas make one cedi."""

from decimal import Decimal, InvalidOperation

LARGEST = 10_000_000_00  # Ten million cedis.


def to_pesewas(text):
    """Read a typed amount, such as "7,800" or "GH₵ 49.50"."""
    text = text.upper().replace("GH₵", "").replace("GHS", "")
    text = text.replace(",", "").replace(" ", "")
    if not text.replace(".", "", 1).isascii():
        raise ValueError("Enter an amount in numbers, such as 250.00.")
    if not text.replace(".", "", 1).isdigit():
        raise ValueError("Enter an amount in numbers, such as 250.00.")
    try:
        pesewas = Decimal(text) * 100
    except InvalidOperation:
        raise ValueError(
            "Enter an amount in numbers, such as 250.00."
        ) from None
    if pesewas != int(pesewas):
        raise ValueError("Use no more than two decimal places.")
    if pesewas <= 0:
        raise ValueError("The amount must be more than zero.")
    if pesewas > LARGEST:
        raise ValueError("The largest amount is GH₵ 10,000,000.")
    return int(pesewas)


def short(pesewas):
    """For a limit in a sentence: GH₵ 5,000"""
    return cedis(pesewas).removesuffix(".00")


def plain(pesewas):
    """For a form field: 7800.00"""
    return f"{pesewas // 100}.{pesewas % 100:02}"


def readable(pesewas):
    """For a form field with large limits: 25,000 or 1,250.50"""
    return f"{pesewas // 100:,}.{pesewas % 100:02}".removesuffix(".00")


def cedis(pesewas):
    """For reading: GH₵ 7,800.00"""
    if pesewas is None:
        return "No amount yet"
    sign = "-" if pesewas < 0 else ""
    pesewas = abs(pesewas)
    return f"{sign}GH₵\u00a0{pesewas // 100:,}.{pesewas % 100:02}"
