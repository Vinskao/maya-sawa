"""Company name by record code (2330, AVGO-US) for text people read, such as the podcast show notes."""
import logging
import re

logger = logging.getLogger(__name__)


def plain_name(name, code: str) -> str:
    """Research records often repeat the code or add a note: 「台達電 2308（電源與散熱）」 -> 「台達電」."""
    short = re.split(r'[（(]', name or '', maxsplit=1)[0]
    return re.sub(rf'\s*\b{re.escape(code.split("-")[0])}\b.*$', '', short).strip()


def company_names(industry_names, research_records) -> dict[str, str]:
    """Industry groups first, then research records for the rest. One source failing leaves the other."""
    names = {}
    try:
        names.update({row['code']: name for row in research_records() if (name := plain_name(row.get('name'), row['code']))})
    except Exception:
        logger.warning('Research names unavailable', exc_info=True)
    try:
        names.update(industry_names())
    except Exception:
        logger.warning('Industry names unavailable', exc_info=True)
    return names
