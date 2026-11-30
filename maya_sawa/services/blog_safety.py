"""Content filter for agent-written articles (2026-11-30).

Skill articles are generated from private working notes, which can contain adult game-mod details, credentials and
personal data. The agent must rewrite them out; this filter is the server-side backstop: any finding blocks the import.
Findings name a category only, never the matched text, so the rejection itself does not leak anything."""
import re

ADULT_ZH = ('色情', '情色', '性愛', '做愛', '自慰', '裸體', '裸露', '全裸', '陰毛', '陰部', '陰莖', '陰道', '乳頭',
            '調教', '肉體', '成人內容', '18禁', '十八禁', '性感內衣', '淫', '春宮', '強暴', '性侵', '凌辱', '羞辱')
ADULT_EN = ('porn', 'porno', 'pornography', 'nsfw', 'nude', 'nudity', 'naked', 'hentai', 'sex', 'sexual', 'sexy',
            'erotic', 'lewd', 'xxx', 'onlyfans', 'pubes', 'pubic', 'nipple', 'genital', 'genitals', 'fetish', 'bdsm',
            'rape', 'violate')
ADULT_RE = re.compile(r'\b(?:' + '|'.join(ADULT_EN) + r')\b', re.I)

PLACEHOLDER = re.compile(r'^(?:<[^>]*>|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?|\*+|x+|\.\.\.|changeme|example|redacted|null|none|""|\'\')$', re.I)
ASSIGNMENT = re.compile(r'\b[A-Za-z0-9_]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)[A-Za-z0-9_]*\s*[:=]\s*["\']?([^\s"\'`,;]+)', re.I)
SECRETS = {
    'secret:github-token': re.compile(r'\bgh[pousr]_[A-Za-z0-9]{30,}'),
    'secret:openai-key': re.compile(r'\bsk-[A-Za-z0-9_-]{20,}'),
    'secret:aws-key': re.compile(r'\bAKIA[0-9A-Z]{16}\b'),
    'secret:slack-token': re.compile(r'\bxox[abprs]-[A-Za-z0-9-]{10,}'),
    'secret:jwt': re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{10,}'),
    'secret:private-key': re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----'),
    'secret:telegram-bot': re.compile(r'\b\d{8,10}:AA[A-Za-z0-9_-]{30,}'),
}
EMAIL = re.compile(r'\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b')
PUBLIC_EMAIL_DOMAINS = {'anthropic.com', 'example.com', 'example.org'}
INTERNAL_IP = re.compile(r'\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b')


def findings(text):
    """Sorted category names found in `text`; empty means it may be published."""
    found = set()
    if any(term in text for term in ADULT_ZH) or ADULT_RE.search(text):
        found.add('adult')
    for name, pattern in SECRETS.items():
        if pattern.search(text):
            found.add(name)
    for match in ASSIGNMENT.finditer(text):
        if not PLACEHOLDER.match(match.group(1)):
            found.add('secret:assignment')
    for match in EMAIL.finditer(text):
        domain = match.group(1).lower()
        if domain not in PUBLIC_EMAIL_DOMAINS and not domain.startswith('noreply'):
            found.add('private:email')
    if INTERNAL_IP.search(text):
        found.add('private:internal-ip')
    return sorted(found)
