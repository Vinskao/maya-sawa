"""Inflation breadth from the BEA workbook (docs/INFLATION_BREADTH.md).

The workbook is built here in the shape BEA publishes (labels, indents, footnote marks, "Less:" lines and the extra totals were
read from table 2.4.5U on 2027-01-01); the prices are made up so that every answer can be worked out by hand."""
import io
import zipfile
from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from maya_sawa.api import market
from maya_sawa.databases import market_macro_db as db_module
from maya_sawa.services import inflation_breadth as breadth, market_macro

MONTHS = [breadth.shift("2024-08", i) for i in range(28)]      # 2024-08 … 2026-11
# label, indent, spending, yearly price change in percent (None = worked out from nothing, a heading)
BASKET = [
    ("        Personal consumption expenditures", 1000, 3.8), ("Goods", 400, 2.0), ("    Durable goods", 150, 1.0),
    ("        Motor vehicles and parts (4)", 100, 1.0), ("            New motor vehicles (55)", 60, 1.0), ("            Used motor vehicles (58)", 40, -5.0),
    ("        Recreational goods and vehicles", 50, 3.5), ("    Nondurable goods", 250, 4.0),
    ("        Food and beverages purchased for off-premises consumption", 120, 2.5), ("            Cereals", 20, 2.9), ("            Beef and veal", 100, 9.0),
    ("        Gasoline and other energy goods", 130, 12.0), ("            Gasoline \\1\\", 130, 12.0),
    ("Services", 600, 4.5), ("    Household consumption expenditures (for services)", 550, 4.5),
    ("        Housing and utilities", 300, 3.3), ("            Housing (20)", 260, 3.2), ("            Electricity (27)", 40, 6.0),
    ("        Net foreign travel", 10, 50.0), ("            Foreign travel by U.S. residents (129)", 50, 4.0), ("            Less: Expenditures in the United States by nonresidents (130)", 40, 2.0),
    ("        Financial services and insurance", 240, 5.0), ("            Net household insurance", 240, 5.0), ("                Household insurance premiums", 260, 5.0), ("                Less: Household insurance normal losses", 20, 5.0),
    ("    Final consumption expenditures of nonprofit institutions serving households (NPISHs) (132)", 50, 3.0),
    ("        Gross output of nonprofit institutions (133)", 200, 3.0), ("        Less: Receipts from sales of goods and services by nonprofit institutions (134)", 150, 3.0),
]
EXTRAS = [("    PCE excluding food and energy\\2\\", 710, 3.4), ("    PCE goods excluding food and energy\\2\\", 150, 1.0), ("    PCE services excluding energy", 560, 3.7)]
# By hand, the items: new 1.0, used -5.0, recreational 3.5, cereals 2.9, beef 9.0, gasoline 12.0, housing 3.2, electricity 6.0,
# trips abroad 4.0, insurance 5.0, nonprofits 3.0 -> 8 of 11 at 3% or more.


def workbook(two_row_header=False, change=lambda label, percent, month: percent, rows=None, sheets=("U20404-M", "U20405-M"), unpriced=()):
    shared: list[str] = []

    def text(value):
        shared.append(value)
        return f'<c r="{{}}" t="s"><v>{len(shared) - 1}</v></c>'

    def name(col):
        out = ""
        while col:
            col, left = divmod(col - 1, 26)
            out = chr(65 + left) + out
        return out

    def sheet(prices):
        grid = [[(1, text("Table 2.4.4U. Price Indexes"))], [(1, text("[Index numbers, 2017=100]"))], [(1, text("Bureau of Economic Analysis"))], [(1, text("Data published December 23, 2026"))], []]
        if two_row_header:
            grid += [[(1, text("Line"))] + [(4 + i, f'<c r="{{}}"><v>{month[:4]}</v></c>') for i, month in enumerate(MONTHS) if i == 0 or month.endswith("-01")],
                     [(4 + i, text("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()[int(month[5:]) - 1])) for i, month in enumerate(MONTHS)]]
        else:
            grid += [[(1, text("Line"))] + [(4 + i, text(month.replace("-", "M"))) for i, month in enumerate(MONTHS)]]
        lines = [(str(i), *row) for i, row in enumerate(rows or BASKET, 1)] + [("", "Additional aggregates:", None, None)] + [(str(i), *row) for i, row in enumerate(EXTRAS, 370)]
        for number, label, spending, percent in lines:
            cells = [(1, text(number)), (2, text(label))]
            if spending is not None:
                cells.append((3, text("DPCERG")))
                level, levels = 100.0, {}
                for i, month in enumerate(MONTHS):
                    levels[month] = level if i < 12 else levels[MONTHS[i - 12]] * (1 + change(label, percent, month) / 100)
                cells += [(4 + i, text("---") if prices and label in unpriced else f'<c r="{{}}"><v>{levels[month] if prices else spending}</v></c>') for i, month in enumerate(MONTHS)]
            grid.append(cells)
        body = "".join(f'<row r="{r}">' + "".join(cell.format(f"{name(col)}{r}") for col, cell in cells) + "</row>" for r, cells in enumerate(grid, 1))
        return f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{body}</sheetData></worksheet>'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as book:
        for i, prices in enumerate((True, False), 1):
            book.writestr(f"xl/worksheets/sheet{i}.xml", sheet(prices))
        book.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                      + '<sheet name="U20404-Q" sheetId="9" r:id="rId9"/>' + "".join(f'<sheet name="{one}" sheetId="{i}" r:id="rId{i}"/>' for i, one in enumerate(sheets, 1)) + "</sheets></workbook>")
        book.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                      + "".join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>' for i in (1, 2)) + "</Relationships>")
        book.writestr("xl/sharedStrings.xml", '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">' + "".join(f'<si><t xml:space="preserve">{escape(one)}</t></si>' for one in shared) + "</sst>")
    return out.getvalue()


@pytest.fixture(autouse=True)
def small_basket(monkeypatch):
    monkeypatch.setattr(breadth, "MIN_ITEMS", 5)


def test_counts_the_finest_items_by_number_and_by_spending():
    found = breadth.from_workbook(workbook())
    now = found["history"][-1]
    assert (found["month"], found["published"], now["items"]) == ("2026-11", "December 23, 2026", 11)
    assert now["count"] == 72.7                                   # 8 of 11
    fast, all_items = 50 + 100 + 130 + 260 + 40 + 50 + 240 + 50, 1040   # the visitors' 40 is nobody's purchase
    assert now["weight"] == round(100 * fast / all_items, 1)
    assert found["checks"]["itemsAgainstTotal"] == 0
    names = {item["name"] for item in found["items"]}
    assert "Net household insurance" in names and "Household insurance premiums" not in names
    assert "Foreign travel by U.S. residents" in names and not any(name.startswith("Less") for name in names)
    assert not any("PCE" in name for name in names)               # the extra totals are not items


def test_lines_without_a_price_index_are_left_out_or_counted_one_level_up(monkeypatch):
    # Read from table 2.4.4U on 2027-01-01: four lines have no price index ("---"). The first version stopped at the first of them.
    monkeypatch.setattr(breadth, "MIN_PRICED", 0.9)
    rows = [row for row in BASKET if "Motor" not in row[0] and "motor" not in row[0]]
    at = next(i for i, row in enumerate(rows) if "Housing (20)" in row[0])
    rows[at + 1:at + 1] = [("                Stationary homes", 250, 3.2), ("                Landlord durables", 10, 3.2)]
    rows.insert(3, ("        Motor vehicles and parts (4)", 100, 1.0))
    gone = ("                Stationary homes", "                Landlord durables", "        Net foreign travel", "        Recreational goods and vehicles")
    found = breadth.from_workbook(workbook(rows=rows, unpriced=gone))
    names = {item["name"] for item in found["items"]}
    assert "Housing" in names and not names & {"Stationary homes", "Landlord durables", "Recreational goods and vehicles"}
    assert {"Cereals", "Foreign travel by U.S. residents", "Net household insurance"} <= names
    assert (found["checks"]["lines"], found["checks"]["priced"], found["checks"]["itemsAgainstTotal"]) == (10, 9, 0)


@pytest.mark.parametrize("label", ["PCE excluding food and energy\\2\\", "  PCE excluding food and energy2", "PCE excluding food and energy"])
def test_reads_a_label_with_any_kind_of_footnote_mark(label):
    assert breadth.plain(label) == "pce excluding food and energy"


@pytest.mark.parametrize(("label", "shown"), [("Household appliances (part of 33)", "Household appliances"), ("Furniture and furnishings (parts of 31 and 32)", "Furniture and furnishings"), ("Video equipment (75, 76, and part of 93)", "Video equipment"), ("Women's and girls' clothing (10)", "Women's and girls' clothing")])
def test_leaves_the_line_references_out_of_the_name(label, shown):
    assert breadth.title(label) == shown


def test_says_which_line_has_no_price_when_too_many_are_missing():
    with pytest.raises(ValueError, match="bea_prices_match_10_of_11_recreational goods"):
        breadth.from_workbook(workbook(unpriced=("        Recreational goods and vehicles",)))


def test_core_leaves_out_food_and_energy_and_matches_the_published_total():
    found = breadth.from_workbook(workbook())
    now = found["history"][-1]
    assert found["checks"]["coreAgainstPublished"] == 0
    assert now["coreCount"] == round(100 * 5 / 7, 1)              # new, used, recreational, housing, trips, insurance, nonprofits
    assert (now["pce"], now["core"], now["services"], now["goods"], now["housing"]) == (3.8, 3.4, 3.7, 1.0, 3.2)


def test_core_share_is_left_empty_when_the_core_items_do_not_match():
    rows = [(label.replace("Electricity (27)", "Power"), *rest) for label, *rest in BASKET]
    now = breadth.from_workbook(workbook(rows=rows))["history"][-1]
    assert (now["coreCount"], now["coreWeight"], now["count"]) == (None, None, 72.7)


def test_exactly_three_percent_counts():
    assert next(item for item in breadth.from_workbook(workbook())["items"] if item["name"].startswith("Final consumption"))["change"] == 3.0


def test_bands_and_groups_cover_the_whole_basket():
    found = breadth.from_workbook(workbook())
    assert abs(sum(band["count"] for band in found["bands"]) - 100) < 0.5 and abs(sum(band["weight"] for band in found["bands"]) - 100) < 0.5
    groups = {group["name"]: group for group in found["groups"]}
    assert groups["Motor vehicles and parts"]["fast"] == 0 and groups["Motor vehicles and parts"]["items"] == 2
    assert groups["Housing and utilities"] == {"name": "Housing and utilities", "change": 3.3, "before": 3.3, "items": 2, "fast": 2, "weight": 28.8, "fastWeight": 100.0}
    assert sum(group["items"] for group in found["groups"]) == 11


def test_shows_a_widening_as_a_higher_share():
    wide = workbook(change=lambda label, percent, month: 4.0 if month == "2026-11" and "Cereals" in label else percent)
    history = breadth.from_workbook(wide)["history"]
    assert [row["count"] for row in history[-2:]] == [72.7, 81.8]
    assert history[-1]["faster"] == round(100 / 11, 1)


def test_keeps_enough_decimals_for_the_page_to_round_once():
    """3.2451 kept as 3.25 would be shown as 3.3%, one tenth above what BEA publishes."""
    close = workbook(change=lambda label, percent, month: 3.2451 if label.startswith("    PCE excluding") or "Cereals" in label else percent)
    found = breadth.from_workbook(close)
    assert found["history"][-1]["core"] == 3.2451
    assert next(item for item in found["items"] if item["name"] == "Cereals")["change"] == 3.2451


def test_reads_a_header_of_years_over_months_too():
    assert breadth.from_workbook(workbook(two_row_header=True))["history"] == breadth.from_workbook(workbook())["history"]


@pytest.mark.parametrize("raw, reason", [
    (lambda: workbook(rows=[row for row in BASKET if "Beef" not in row[0]]), "do_not_add_up"),
    (lambda: workbook(sheets=("Contents", "U20405-M")), "sheet_missing"),
])
def test_refuses_a_file_that_does_not_add_up(raw, reason):
    with pytest.raises(ValueError, match=reason):
        breadth.from_workbook(raw())


@pytest.fixture
def database(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=__import__("sqlalchemy.pool", fromlist=["StaticPool"]).StaticPool)
    db_module.Base.metadata.create_all(engine)
    store = market_macro.market_macro_db
    monkeypatch.setattr(store, "sessions", sessionmaker(bind=engine))
    monkeypatch.setattr(store, "reserve_source_call", lambda *a, **k: 1)
    monkeypatch.setattr(market_macro, "_macro_local_cache", market_macro.LocalTTLCache(max_entries=32))
    return store


def test_downloads_once_a_month_and_keeps_the_reading_fresh(database, monkeypatch):
    asked = []

    def answer(url, last_modified):
        asked.append(last_modified)
        return (304, b"", last_modified) if last_modified else (200, workbook(), "Wed, 23 Dec 2026 13:30:00 GMT")
    monkeypatch.setattr(market_macro, "_download_if_newer", answer)
    service = market_macro.MarketMacroService()
    assert service._fetch_inflation_breadth() > 0
    assert service._fetch_inflation_breadth() == 0 and len(asked) == 1     # looked at less than 11 hours ago
    first = database.load_cached_payload(market_macro.BREADTH_CODE)
    database.save_cached_series([{**first, "fetchedAt": (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()}])
    assert service._fetch_inflation_breadth() > 0
    assert asked == [None, "Wed, 23 Dec 2026 13:30:00 GMT"]
    again = database.load_cached_payload(market_macro.BREADTH_CODE)
    assert again["history"] == first["history"] and again["fetchedAt"] > first["fetchedAt"]
    assert set(market_macro.BREADTH_SERIES) <= market_macro.FREE_CACHE_CODES
    assert market_macro._macro_local_cache.get("series:US_PCE_BREADTH_3PCT")["history"][-1] == {"period": "2026-11", "value": "72.7"}


def test_counts_again_at_once_when_the_way_of_counting_changed(database, monkeypatch):
    asked = []
    monkeypatch.setattr(market_macro, "_download_if_newer", lambda url, last_modified: asked.append(last_modified) or (200, workbook(), "Wed, 23 Dec 2026 13:30:00 GMT"))
    database.save_cached_series([{"code": market_macro.BREADTH_CODE, "month": "2026-11", "version": 1, "lastModified": "Wed, 23 Dec 2026 13:30:00 GMT",
                                  "fetchedAt": datetime.now(timezone.utc).isoformat()}])
    assert market_macro.MarketMacroService()._fetch_inflation_breadth() > 0
    assert asked == [None] and database.load_cached_payload(market_macro.BREADTH_CODE)["version"] == breadth.VERSION


def test_a_broken_file_keeps_the_last_reading(database, monkeypatch):
    database.save_cached_series([{"code": market_macro.BREADTH_CODE, "month": "2026-10", "fetchedAt": "2026-12-01T00:00:00+00:00"}])
    monkeypatch.setattr(market_macro, "_download_if_newer", lambda *a: (200, workbook(sheets=("a", "b")), None))
    with pytest.raises(ValueError):
        market_macro.MarketMacroService()._fetch_inflation_breadth()
    assert database.load_cached_payload(market_macro.BREADTH_CODE)["month"] == "2026-10"


def test_the_route_is_public_and_says_when_there_is_nothing_yet(database):
    app = FastAPI()
    app.include_router(market.router)
    client, path = TestClient(app), f"{market.router.prefix}/dashboard/inflation-breadth"
    assert client.get(path).status_code == 503
    database.save_cached_series([{"code": market_macro.BREADTH_CODE, "month": "2026-11", "lastModified": "x", "fetchedAt": "2026-12-24T00:00:00+00:00"}])
    answer = client.get(path)
    assert answer.status_code == 200 and answer.json() == {"month": "2026-11", "fetchedAt": "2026-12-24T00:00:00+00:00"}
