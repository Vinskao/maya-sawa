"""Who the signed-in user is, and how characters feel about each other, for the Maya chat prompt.

- QA_USER_CHARACTERS maps a Keycloak sign-in (preferred_username / email) to a character:
  "tianyikao@gmail.com:Wavo". The AI character then talks to that user as that character.
- Relationships come from the public GET /tymb/people/relationships/{name} (each character's own
  view of the others: label plus love / lust / friendship / hatred, 0-100), cached for 5 minutes.
"""
import contextvars
import logging
import time
from typing import Dict, Iterable, List, Optional

import httpx

from ..core.config.config import Config

logger = logging.getLogger(__name__)

CACHE_SECONDS = 300
MAX_NAMES = 6
_cache: Dict[str, tuple] = {}

# Extra prompt text for the current request (set by the API, read where the chain calls the model).
request_context: contextvars.ContextVar[str] = contextvars.ContextVar("qa_request_context", default="")


def user_character(claims: Optional[dict]) -> Optional[str]:
    """The character name mapped to this sign-in, or None."""
    if not claims:
        return None
    ids = {str(claims.get(k) or "").strip().lower() for k in ("preferred_username", "email")} - {""}
    for pair in (Config.QA_USER_CHARACTERS or "").split(","):
        login, _, name = pair.partition(":")
        if login.strip().lower() in ids and name.strip():
            return name.strip()
    return None


def fetch_relationships(name: str) -> List[dict]:
    """`name`'s view of every other character; [] when unavailable."""
    now = time.time()
    hit = _cache.get(name)
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    base = (Config.PUBLIC_API_BASE_URL or "https://tymultiverse.cc").rstrip("/")
    try:
        response = httpx.get(f"{base}/tymb/people/relationships/{name}", timeout=5)
        data = response.json().get("data") if response.status_code == 200 else None
        rows = data if isinstance(data, list) else []
    except Exception as exc:
        logger.warning("relationships for %s unavailable: %s", name, exc)
        rows = []
    _cache[name] = (now, rows)
    return rows


def _line(person: str, row: dict) -> str:
    return (f"- {person} → {row.get('name')}：{row.get('label') or row.get('kind') or '陌生人'}；"
            f"love {row.get('love', 0)}、lust {row.get('lust', 0)}、"
            f"friendship {row.get('friendship', 0)}、hatred {row.get('hatred', 0)}")


def relationship_lines(people: Iterable[str]) -> List[str]:
    """Both directions for every pair among `people` (the AI character first)."""
    names = [n for i, n in enumerate(people) if n and n not in list(people)[:i]][:MAX_NAMES]
    lines = []
    for person in names:
        rows = {str(r.get("name")): r for r in fetch_relationships(person)}
        for other in names:
            if other != person and other in rows:
                lines.append(_line(person, rows[other]))
    return lines


def names_in(text: str, known: Iterable[str]) -> List[str]:
    lower = (text or "").lower()
    return [n for n in known if n and len(n) >= 2 and n.lower() in lower]


STYLE = (
    "【說話方式】你是在跟人聊天，不是在寫文件。像真人一樣自然地回：先直接回答對方問的那件事，"
    "通常 1–3 句話就夠，用口語、可以有情緒和停頓。問「我是誰」「你好嗎」這類簡單問題，就簡單回，"
    "不要列清單、不要用標題或條列、不要加粗、不要補一堆沒人問的背景資料或使用說明、不要自我介紹功能。"
    "不確定的事就用口語說不確定，不要編；對方想知道更多再慢慢說。"
)


def build_context(self_name: str, query: str, known_names: Iterable[str],
                  user_name: Optional[str], user_profile: str = "") -> str:
    """Prompt block: who is talking (if mapped) and the relationships among the people involved."""
    people = [self_name] + ([user_name] if user_name else []) + names_in(query, known_names)
    parts = [STYLE]
    if user_name and user_name != self_name:
        parts.append(
            f"【對話對象】正在跟你說話的使用者就是 {user_name} 本人。請以你（{self_name}）對 {user_name} 的認識、"
            f"兩人的關係與感情來回應，直接稱呼對方 {user_name}，不要把對方當成陌生訪客。\n"
            f"{user_name} 的資料：{user_profile.strip()}"
        )
    lines = relationship_lines(people)
    if lines:
        parts.append(
            "【角色之間的關係】分數 0–100，是每個角色自己的感受（方向有差別）。"
            "回答時讓這些關係自然影響語氣與內容，不要逐條唸出分數：\n" + "\n".join(lines)
        )
    return "\n\n".join(parts)


def with_context(prompt):
    """Prefix the current request's context to a prompt string."""
    extra = request_context.get()
    if not extra or not isinstance(prompt, str):
        return prompt
    return f"{extra}\n\n{prompt}"
