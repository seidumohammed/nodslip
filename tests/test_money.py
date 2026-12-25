import pytest

from spending.money import cedis, plain, to_pesewas


@pytest.mark.parametrize(
    "typed, pesewas",
    [
        ("7800", 780000),
        ("7,800.00", 780000),
        ("GH₵ 49.5", 4950),
        ("ghs 0.01", 1),
        ("0.29", 29),
        ("10000000", 1000000000),
    ],
)
def test_reading_an_amount(typed, pesewas):
    assert to_pesewas(typed) == pesewas


@pytest.mark.parametrize(
    "typed",
    [
        "",
        ".",
        "0",
        "-5",
        "1.005",
        "1e5",
        "ten",
        "NaN",
        "10000000.01",
        "٣",
        "²",
    ],
)
def test_refusing_an_amount(typed):
    with pytest.raises(ValueError):
        to_pesewas(typed)


def test_showing_an_amount():
    assert plain(780005) == "7800.05"
    assert cedis(780005) == "GH₵\u00a07,800.05"
