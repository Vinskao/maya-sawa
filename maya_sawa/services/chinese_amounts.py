"""Money and head counts in the Chinese number system, worked out by code instead of by a language model.

A model reads "230.42, USD billion" as 「230.42 億美元」, ten times too small, and nothing downstream can tell. Every amount a
writer may quote therefore carries its ready-made Chinese form (docs/MACRO_RELEASES.md)."""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# Unit as stored -> (how much one unit is, what it counts).
_UNITS = {
    "USD billion": (Decimal(10) ** 9, "美元"), "billions of dollars": (Decimal(10) ** 9, "美元"),
    "millions of dollars": (Decimal(10) ** 6, "美元"), "USD": (Decimal(1), "美元"),
    "EUR billion": (Decimal(10) ** 9, "歐元"), "JPY trillion": (Decimal(10) ** 12, "日圓"),
    "TWD 100 million": (Decimal(10) ** 8, "元"), "NTD million": (Decimal(10) ** 6, "元"), "NTD thousand": (Decimal(10) ** 3, "元"),
    "persons": (Decimal(1), "人"), "thousand persons": (Decimal(10) ** 3, "人"), "million persons": (Decimal(10) ** 6, "人"),
}
_SCALES = ((Decimal(10) ** 12, "兆"), (Decimal(10) ** 8, "億"), (Decimal(10) ** 4, "萬"))


def _rounded(number: Decimal, scale: str) -> str:
    # 兆 needs its decimals (6.75 兆), and so does 1.59 億; 2,304 億 does not.
    places = 2 if scale == "兆" or (scale == "億" and number < 10 and number != number.to_integral()) else 1 if number < 100 else 0
    text = f"{number.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP):,}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def amount_zh(value, unit: str) -> str | None:
    """「2,304 億美元」, 「6.75 兆美元」, 「18.1 萬人」; None when the unit is not an amount or the value is missing."""
    if unit not in _UNITS or value is None:
        return None
    try:
        size, noun = _UNITS[unit]
        total = Decimal(str(value).strip()) * size
    except InvalidOperation:
        return None
    if not total.is_finite():
        return None
    sign, total = "-" if total < 0 else "", abs(total)
    for scale, name in _SCALES:
        if total >= scale:
            return f"{sign}{_rounded(total / scale, name)} {name}{noun}"
    return f"{sign}{_rounded(total, '')} {noun}"


def with_chinese_amounts(indicator: dict) -> dict:
    """The indicator plus valueZh, previousZh and changeZh (signed) where they are amounts; other indicators unchanged."""
    unit = indicator.get("unit") or ""
    added = {"valueZh": amount_zh(indicator.get("value"), unit), "previousZh": amount_zh(indicator.get("previousValue"), unit)}
    change = amount_zh(indicator.get("change"), unit)
    if change:
        added["changeZh"] = change if change.startswith("-") else "+" + change
    return {**indicator, **{key: text for key, text in added.items() if text}}
