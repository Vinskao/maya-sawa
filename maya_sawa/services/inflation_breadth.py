"""How widely U.S. consumer prices are rising, worked out from the BEA's own detail (docs/INFLATION_BREADTH.md).

The Section 2 "Underlying Detail" workbook holds a price index (table 2.4.4U) and the spending (2.4.5U) of every line of
personal consumption. The finest lines are the basket. For each month this module counts the lines whose price is at least
3% above a year earlier, by number and by spending. Pure functions: no network, no database.
"""
from __future__ import annotations

import io
import re
import zipfile
from bisect import bisect_right
from collections.abc import Collection
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

WORKBOOK_URL = "https://apps.bea.gov/national/Release/XLS/Underlying/Section2All_xls.xlsx"
SOURCE_PAGE = "https://apps.bea.gov/iTable/?reqid=19&step=3&isuri=1&nipa_table_list=2017&categories=underlying"
PRICES, SPENDING = "20404", "20405"
FIRST_MONTH = "2000-01"          # first month shown; prices are read from a year and a quarter earlier
THRESHOLD = 3.0
BANDS = ((None, 0.0), (0.0, 2.0), (2.0, 3.0), (3.0, 5.0), (5.0, None))
SUM_TOLERANCE = 0.005
MIN_ITEMS = 120
VERSION = 2        # raise it when the way of counting changes, so a stored reading is made again instead of waiting for a new file
MIN_PRICED = 0.95                # share of the items that need a price index
FOOD = "food and beverages purchased for off-premises consumption"
ENERGY = ("gasoline and other energy goods", "electricity", "natural gas")
TOTAL = "personal consumption expenditures"
# A line with a "Less:" line under it is a net figure, so the net line itself is the item. Net foreign travel is the exception:
# its net is a small difference of two large amounts, so the trips abroad are items and the visitors' spending is left out.
OPEN_NET = "net foreign travel"
EXTRA_TOTALS = ("additional aggregates", "addend")    # the heading after the basket; a line without numbers is only a line without a price index
# The groups on the page: the lines right under these headings, and the services nonprofits give away.
GROUP_PARENTS = ("durable goods", "nondurable goods", "household consumption expenditures")
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_MONTHS = {name: i for i, name in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1)}


def shift(month: str, by: int) -> str:
    """'2026-01' moved by a number of months."""
    at = int(month[:4]) * 12 + int(month[5:7]) - 1 + by
    return f"{at // 12:04d}-{at % 12 + 1:02d}"


@dataclass
class Line:
    label: str
    indent: int
    code: str
    values: dict[str, float]
    children: list["Line"] = field(default_factory=list)
    parent: "Line | None" = None

    @property
    def name(self) -> str:
        return plain(self.label)

    @property
    def path(self) -> tuple[str, ...]:
        return (*(self.parent.path if self.parent else ()), self.name)

    @property
    def less(self) -> bool:
        return self.name.startswith("less:")


def plain(label: str) -> str:
    """A label without footnote marks (\\1\\), the line numbers in brackets and capitals."""
    text = re.sub(r"\\\d+\\|\\\d+/|(?<=[a-z])\d$", "", label.strip())
    text = re.sub(r"\s*\((?:NPISHs?|for services|PCE|(?:parts? of )?\d[\d\s,.a-z-]*)\)", "", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip().lower()


def title(label: str) -> str:
    text = re.sub(r"\\\d+\\|\\\d+/|(?<=[a-z])\d$", "", label.strip())
    return re.sub(r"\s+", " ", re.sub(r"\s*\((?:parts? of )?\d[\d\s,.a-z-]*\)", "", text)).strip()


def _column(reference: str) -> int:
    at = 0
    for sign in reference:
        if not sign.isalpha():
            break
        at = at * 26 + ord(sign) - 64
    return at


def _month(text: str) -> str | None:
    found = re.fullmatch(r"(\d{4})\s*[-M:]?\s*(0?[1-9]|1[0-2])", text.strip().upper())
    return f"{found.group(1)}-{int(found.group(2)):02d}" if found else None


def _header(rows: list[dict[int, str]]) -> dict[int, str]:
    """Column -> month, from one row of 1959M01 or from a row of years above a row of months."""
    last = rows[-1]
    single = {col: month for col, text in last.items() if (month := _month(text))}
    if len(single) >= 12:
        return single
    if len(rows) < 2:
        return {}
    names = {col: _MONTHS.get(text.strip().upper()[:3]) or (int(text) if re.fullmatch(r"0?[1-9]|1[0-2]", text.strip()) else None) for col, text in last.items()}
    years = {col: text.strip() for col, text in rows[-2].items() if re.fullmatch(r"(19|20)\d{2}", text.strip())}
    if sum(1 for month in names.values() if month) < 12 or not years:
        return {}
    starts, out = sorted(years), {}
    for col, month in names.items():
        at = bisect_right(starts, col) - 1      # a year may be written once over its twelve months
        if month and at >= 0:
            out[col] = f"{years[starts[at]]}-{month:02d}"
    return out


def read_table(raw: bytes, number: str, since: str) -> tuple[list[Line], str]:
    """The lines of one monthly table in order, and the sentence of the sheet that says when it was published."""
    with zipfile.ZipFile(io.BytesIO(raw)) as book:
        names = {sheet.get("name", ""): sheet.get(_REL) for sheet in ET.fromstring(book.read("xl/workbook.xml")).iter(f"{_NS}sheet")}
        chosen = next((rid for name, rid in names.items() if number in name and re.search(r"(-M|month|mnth)\s*$", name, re.I)), None)
        if not chosen:
            raise ValueError(f"bea_sheet_missing_{number}")
        target = next(rel.get("Target", "") for rel in ET.fromstring(book.read("xl/_rels/workbook.xml.rels")) if rel.get("Id") == chosen)
        shared = ["".join(node.text or "" for node in item.iter(f"{_NS}t"))
                  for item in ET.fromstring(book.read("xl/sharedStrings.xml"))] if "xl/sharedStrings.xml" in book.namelist() else []
        styles = ET.fromstring(book.read("xl/styles.xml")) if "xl/styles.xml" in book.namelist() else None
        formats = styles.find(f"{_NS}cellXfs") if styles is not None else None
        indents = [int((xf.find(f"{_NS}alignment").get("indent") or 0) if xf.find(f"{_NS}alignment") is not None else 0) for xf in formats] if formats is not None else []
        lines, head, months, published = [], [], {}, ""
        path = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
        with book.open(path) as sheet:
            for _event, row in ET.iterparse(sheet):
                if row.tag != f"{_NS}row":
                    continue
                cells, style = {}, {}
                for cell in row:
                    col = _column(cell.get("r", ""))
                    if months and col > 3 and col not in months:
                        continue
                    value = cell.find(f"{_NS}v")
                    kind = cell.get("t")
                    text = "".join(node.text or "" for node in cell.iter(f"{_NS}t")) if kind == "inlineStr" else "" if value is None else value.text or ""
                    if kind == "s" and text:
                        text = shared[int(text)]
                    if text:
                        cells[col] = text
                        style[col] = int(cell.get("s") or 0)
                row.clear()
                if not months:
                    head.append(cells)
                    published = next((text.strip() for text in cells.values() if re.match(r"data published", text.strip(), re.I)), published)
                    months = {col: month for col, month in _header(head[-2:]).items() if month >= since}
                    continue
                label = cells.get(2, "") or (cells.get(1, "") if not re.fullmatch(r"\s*\d+(\.0)?\s*", cells.get(1, "")) else "")
                if not label.strip():
                    continue
                values = {}
                for col, month in months.items():
                    try:
                        values[month] = float(cells[col].replace(",", ""))
                    except (KeyError, ValueError):
                        continue
                marked = indents[style[2]] if 2 in style and style[2] < len(indents) else 0
                lines.append(Line(label.strip(), len(label) - len(label.lstrip()) or marked, cells.get(3, "").strip(), values))
    if not months or not lines:
        raise ValueError(f"bea_sheet_unreadable_{number}")
    return lines, published


def tree(lines: list[Line]) -> tuple[Line, dict[str, Line]]:
    """The basket as a tree under its total, and the extra totals listed after it ("PCE excluding food and energy")."""
    total = next((line for line in lines if line.name == TOTAL and line.values), None)
    if total is None:
        raise ValueError("bea_total_missing")
    at = lines.index(total) + 1
    above, extras = [], {}
    while at < len(lines) and not lines[at].name.startswith(EXTRA_TOTALS):
        line = lines[at]
        while above and above[-1].indent >= line.indent:
            above.pop()
        line.parent = above[-1] if above else total
        line.parent.children.append(line)
        above.append(line)
        at += 1
    for line in lines[at:]:
        if line.values:
            extras.setdefault(line.name, line)
    return total, extras


def basket(total: Line, priced: Collection[tuple[str, ...]]) -> tuple[list[Line], list[Line]]:
    """The items, and the lines that are subtracted in the total but are nobody's purchase.

    Where BEA gives a price for a line but for none of its parts (rented homes: the home and the landlord's appliances), the line is the item."""
    items, subtracted = [], []

    def walk(line: Line) -> None:
        net = any(child.less for child in line.children) and line.name != OPEN_NET
        if not line.children or net or (line.path in priced and not any(child.path in priced for child in line.children)):
            items.append(line)
            return
        for child in line.children:
            subtracted.append(child) if child.less else walk(child)
    walk(total)
    return items, subtracted


def _share(part: float, whole: float) -> float | None:
    return round(100 * part / whole, 1) if whole > 0 else None


def measure(price_lines: list[Line], spending_lines: list[Line]) -> dict:
    """Everything the page shows, for every month since FIRST_MONTH. Raises when the basket does not add up to the total."""
    total, extras = tree(spending_lines)
    price_total, price_extras = tree(price_lines)
    prices: dict[tuple[str, ...], Line] = {}

    def index(line: Line) -> None:
        if line.values:
            prices[line.path] = line
        for child in line.children:
            index(child)
    index(price_total)
    items, subtracted = basket(total, prices)
    last = max(total.values)
    added = sum(item.values.get(last, 0) for item in items) - sum(line.values.get(last, 0) for line in subtracted)
    gap = added / total.values[last] - 1
    if abs(gap) > SUM_TOLERANCE:
        raise ValueError(f"bea_items_do_not_add_up_{gap:+.3f}_of_{len(items)}")
    rows = [(item, prices[item.path]) for item in items if item.path in prices]
    if len(rows) < max(MIN_ITEMS, MIN_PRICED * len(items)):
        missing = next(item.name for item in items if item.path not in prices)
        raise ValueError(f"bea_prices_match_{len(rows)}_of_{len(items)}_{missing[:30]}")

    def year(line: Line | None, month: str) -> float | None:
        now, then = (line.values.get(month), line.values.get(shift(month, -12))) if line else (None, None)
        return 100 * (now / then - 1) if now and then and then > 0 else None

    def is_core(item: Line) -> bool:
        return not any(name == FOOD or name in ENERGY for name in item.path)

    core_names = {id(item) for item, _ in rows if is_core(item)}
    core_total = extras.get("pce excluding food and energy")
    core_sum = sum(item.values.get(last, 0) for item in items if is_core(item)) - sum(line.values.get(last, 0) for line in subtracted)
    core_gap = core_sum / core_total.values[last] - 1 if core_total else None
    has_core = core_gap is not None and abs(core_gap) <= SUM_TOLERANCE

    def find(name: str) -> Line | None:
        return price_extras.get(name) or next((line for path, line in prices.items() if path[-1] == name), None)
    core, services, goods, housing = (find(name) for name in ("pce excluding food and energy", "pce services excluding energy", "pce goods excluding food and energy", "housing"))

    def reading(month: str) -> list[tuple[Line, float, float, float | None]]:
        out = []
        for item, price in rows:
            change, weight = year(price, month), item.values.get(month, 0)
            if change is not None and weight > 0:
                out.append((item, change, weight, year(price, shift(month, -3))))
        return out

    # Four decimals, because the page rounds again: 0.2451 kept as 0.25 would be shown as 0.3% where BEA says 0.2%.
    def rounded(value: float | None, digits: int = 4) -> float | None:
        return None if value is None else round(value, digits)

    history, latest = [], []
    months = [month for month in sorted(total.values) if month >= FIRST_MONTH and price_total.values.get(month)]
    for month in months:
        latest = reading(month)
        if len(latest) < MIN_ITEMS:
            continue
        fast = [row for row in latest if row[1] >= THRESHOLD]
        inner = [row for row in latest if id(row[0]) in core_names] if has_core else []
        compared = [row for row in latest if row[3] is not None]
        before = core.values.get(shift(month, -1)) if core else None
        history.append({
            "month": month, "items": len(latest),
            "count": _share(len(fast), len(latest)), "weight": _share(sum(row[2] for row in fast), sum(row[2] for row in latest)),
            "coreCount": _share(sum(row[1] >= THRESHOLD for row in inner), len(inner)),
            "coreWeight": _share(sum(row[2] for row in inner if row[1] >= THRESHOLD), sum(row[2] for row in inner)),
            "faster": _share(sum(row[1] > row[3] for row in compared), len(compared)),
            "pce": rounded(year(price_total, month)), "core": rounded(year(core, month)),
            "coreMonth": rounded(100 * (core.values[month] / before - 1)) if before and core.values.get(month) else None,
            "services": rounded(year(services, month)), "goods": rounded(year(goods, month)), "housing": rounded(year(housing, month)),
        })
    if not history:
        raise ValueError("bea_no_months")
    month = history[-1]["month"]
    latest = reading(month)
    spent = sum(row[2] for row in latest)

    def group_of(item: Line) -> Line:
        line = item
        while line.parent and line.parent.name not in GROUP_PARENTS and line.parent is not total and line.parent.name not in ("goods", "services"):
            line = line.parent
        return line
    groups: dict[int, dict] = {}
    listed = []
    for item, change, weight, _ in latest:
        group = group_of(item)
        seen = groups.setdefault(id(group), {"name": title(group.label), "change": rounded(year(prices.get(group.path), month)), "before": rounded(year(prices.get(group.path), shift(month, -3))), "items": 0, "fast": 0, "spending": 0.0, "fastSpending": 0.0})
        seen["items"] += 1
        seen["spending"] += weight
        if change >= THRESHOLD:
            seen["fast"] += 1
            seen["fastSpending"] += weight
        listed.append({"name": title(item.label), "group": seen["name"], "core": id(item) in core_names, "weight": round(100 * weight / spent, 2),
                       "change": rounded(change), "lastMonth": rounded(year(prices[item.path], shift(month, -1))), "threeMonths": rounded(year(prices[item.path], shift(month, -3)))})

    def inside(change: float, band: tuple) -> bool:
        return (band[0] is None or change >= band[0]) and (band[1] is None or change < band[1])
    return {
        "version": VERSION, "month": month, "threshold": THRESHOLD, "history": history,
        "bands": [{"from": band[0], "to": band[1], "count": _share(sum(inside(row[1], band) for row in latest), len(latest)),
                   "weight": _share(sum(row[2] for row in latest if inside(row[1], band)), spent)} for band in BANDS],
        "groups": [{"name": one["name"], "change": one["change"], "before": one["before"], "items": one["items"], "fast": one["fast"],
                    "weight": _share(one["spending"], spent), "fastWeight": _share(one["fastSpending"], one["spending"])}
                   for one in sorted(groups.values(), key=lambda one: -one["spending"])],
        "items": sorted(listed, key=lambda one: -one["weight"]),
        "checks": {"itemsAgainstTotal": round(100 * gap, 3), "coreAgainstPublished": None if core_gap is None else round(100 * core_gap, 3), "lines": len(items), "priced": len(rows)},
    }


def from_workbook(raw: bytes) -> dict:
    since = shift(FIRST_MONTH, -15)
    prices, published = read_table(raw, PRICES, since)
    spending, _ = read_table(raw, SPENDING, since)
    found = measure(prices, spending)
    stated = re.search(r"([A-Z][a-z]+ \d{1,2}, \d{4})", published)
    return {**found, "published": stated.group(1) if stated else None, "source": "U.S. Bureau of Economic Analysis, tables 2.4.4U and 2.4.5U", "sourceUrl": SOURCE_PAGE}


# The readings that also join the macro series, so the daily analysis and the research tools can quote them.
SERIES = {
    "US_PCE_YOY": ("U.S. PCE price index, year over year (BEA)", "percent", "monthly"),
    "US_PCE_CORE_YOY": ("U.S. core PCE price index, year over year (BEA)", "percent", "monthly"),
    "US_PCE_CORE_MOM": ("U.S. core PCE price index, month over month (BEA)", "percent", "monthly"),
    "US_PCE_CORE_SERVICES_YOY": ("U.S. PCE services excluding energy, prices, year over year (BEA)", "percent", "monthly"),
    "US_PCE_HOUSING_YOY": ("U.S. PCE housing, prices, year over year (BEA)", "percent", "monthly"),
    "US_PCE_BREADTH_3PCT": ("Share of PCE items whose price is at least 3% above a year earlier, by number of items (derived from BEA 2.4.4U)", "percent", "monthly"),
    "US_PCE_BREADTH_3PCT_SPENDING": ("Share of PCE spending on items whose price is at least 3% above a year earlier (derived from BEA 2.4.4U and 2.4.5U)", "percent", "monthly"),
}
_FIELDS = {"US_PCE_YOY": "pce", "US_PCE_CORE_YOY": "core", "US_PCE_CORE_MOM": "coreMonth", "US_PCE_CORE_SERVICES_YOY": "services",
           "US_PCE_HOUSING_YOY": "housing", "US_PCE_BREADTH_3PCT": "count", "US_PCE_BREADTH_3PCT_SPENDING": "weight"}


def series_rows(found: dict) -> list[dict]:
    return [{"code": code, "period": row["month"], "value": row[name]} for code, name in _FIELDS.items() for row in found["history"] if row[name] is not None]
