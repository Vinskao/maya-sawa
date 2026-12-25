"""Every function that reads the founder's whole holdings list has to say here who can see the result (docs/PUBLIC_API.md).
2026-12-26: the event list and the bell named holdings to visitors, because nobody asked that question when they were written."""
import ast
from pathlib import Path

ROOT = Path(__file__).parents[2] / "maya_sawa"
# The stored list, and the two answers that contain all of it.
WHOLE_LIST = {"latest_auto", "get_market_dashboard", "get_market_dashboard_events"}
# What an endpoint may ask for before it answers with holdings.
CHECKS = {"sees_all_holdings", "require_manage_users_request"}

ENDPOINT = "an endpoint: visitors get the three largest, or it is for the manager"
COLLECTS = "decides what the server collects; the answers are about single stocks and never say which are held"
READERS = {
    "api/market.py read_market_dashboard": ENDPOINT,
    "api/market.py read_market_dashboard_events": ENDPOINT,
    "api/market.py list_unclassified_holdings": ENDPOINT,
    "api/market.py put_market_dashboard_custom": ENDPOINT,
    "api/tw_benchmark.py read_benchmark_monitor": ENDPOINT,
    "api/market.py get_market_dashboard": "only read_market_dashboard answers with it",
    "services/benchmark_monitor.py snapshot": "only read_benchmark_monitor answers with it",
    "services/market_selection.py current_selection": "the brief, cut for visitors by visitor_brief; and what to collect",
    "api/market.py instrument_names": "names in the founder's own messages; the bell cuts them with visitor_message",
    "services/sector_linkage.py _held": "alerts to the founder; the bell cuts them with visitor_message",
    "api/market.py _held_stock_codes": "keeps holdings out of the public watch list; a refused proposal goes to the routine",
    "databases/market_dashboard_db.py MarketDashboardDatabase.watch_symbols": "keeps holdings out of the public watch list",
    "main.py _daily_events": "checks the daily draft; a refusal names companies with news, not which are held",
    "main.py _daily_conference_check": "checks the daily draft; a refusal names companies with news, not which are held",
    "main.py _daily_coverage_check": "checks the daily draft; a refusal names companies with news, not which are held",
    "services/market_company_events.py event_symbols": "the event list, cut for visitors by visitor_events",
    "databases/market_dashboard_db.py MarketDashboardDatabase.latest_futures_selections": COLLECTS,
    "services/binance_market.py tracked_symbols": COLLECTS,
    "services/news_digest.py targets": COLLECTS,
    "services/price_fallback.py tracked": COLLECTS,
    "services/shioaji_market.py ShioajiMarketService.refresh_cache_now": COLLECTS,
}


def readers(source: str) -> dict[str, ast.AST]:
    """Function -> its node, for each one that mentions the whole list, called or handed on."""
    found = {}

    def walk(node, path, function):
        for child in ast.iter_child_nodes(node):
            inside, within = path, function
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                inside, within = [*path, child.name], child
            name = child.attr if isinstance(child, ast.Attribute) else child.id if isinstance(child, ast.Name) else None
            if name in WHOLE_LIST:
                found[".".join(path) or "<module>"] = function
            walk(child, inside, within)
    walk(ast.parse(source), [], None)
    return found


def everywhere() -> dict[str, ast.AST]:
    return {f"{file.relative_to(ROOT).as_posix()} {name}": node for file in sorted(ROOT.rglob("*.py"))
            for name, node in readers(file.read_text(encoding="utf-8-sig")).items()}


def is_endpoint(node) -> bool:
    return any("router." in ast.unparse(one) for one in getattr(node, "decorator_list", []))


def is_checked(node) -> bool:
    return any(isinstance(one, ast.Name) and one.id in CHECKS for one in ast.walk(node.args))


def test_every_reader_of_the_whole_list_says_who_sees_the_result():
    found = set(everywhere())
    assert not found - set(READERS), ("These read everything the founder holds. Visitors may only learn the three largest: use "
                                      "sees_all_holdings or services/holdings_visibility.py, then add the function to READERS.")
    assert not set(READERS) - found, "These no longer read the list; take them out of READERS."


def test_an_endpoint_that_reads_the_whole_list_asks_who_is_calling():
    endpoints = {name: node for name, node in everywhere().items() if is_endpoint(node)}
    assert {name for name, why in READERS.items() if why == ENDPOINT} == set(endpoints)
    assert [name for name, node in endpoints.items() if not is_checked(node)] == []


def test_the_search_finds_calls_and_functions_handed_on():
    found = readers('''
@router.get("/new")
async def open_to_all():
    return (await asyncio.to_thread(db.latest_auto))["positions"]

@router.get("/ok")
async def careful(everything: bool = Depends(sees_all_holdings)):
    return db.latest_auto()

class Service:
    def names(self):
        return [row for row in self.db.latest_auto()]

def nothing():
    return db.latest()
''')
    assert set(found) == {"open_to_all", "careful", "Service.names"}
    assert [is_endpoint(found[name]) and not is_checked(found[name]) for name in ("open_to_all", "careful", "Service.names")] == [True, False, False]
