"""Validate cited public URLs and immutable existing analysis references.

A public-looking URL is not proof that its contents support the draft; review must
open the source and verify its evidence, date, and causal claims.
"""
import ipaddress
import re
from urllib.parse import urlsplit

ACCEPTED = ('站內分析寫「種類:代碼:版次」，例如 stock:3081:50、stock:6857-JP:19、macro:US:36、macro-node:REAL-YIELD:5、outlook:AI:5；'
            '期貨分析、研究圖、日線與外部新聞一律放 https 網址')
_REFERENCE = re.compile(r'^(stock|macro|macro-node|outlook):([A-Z0-9-]{1,24}):([1-9][0-9]*)$')


def validate_sources(sources, analyses):
    if not sources or len(sources) > 50 or len(set(sources)) != len(sources):
        raise ValueError('One to 50 distinct sources required')
    for source in sources:
        if not isinstance(source, str) or len(source) > 2048:
            raise ValueError(f'sources 有一項不是文字或太長：{ACCEPTED}')
        match = _REFERENCE.fullmatch(source)
        if match:
            kind, code, revision = match.groups()
            result = analyses.read(kind, code)
            if not any(row['revision'] == int(revision) for row in result['history']):
                raise ValueError(f'sources 的 {source} 沒有這個版次，請改成實際讀到的版次')
            continue
        try:
            url = urlsplit(source)
            host = url.hostname or ''
            if url.scheme != 'https' or not host or url.username or url.password or url.port not in (None, 443):
                raise ValueError('Invalid public URL')
            try:
                address = ipaddress.ip_address(host)
            except ValueError:
                if '.' not in host or host.endswith(('.local', '.internal', '.localhost')):
                    raise ValueError('Invalid public URL')
            else:
                if not address.is_global:
                    raise ValueError('Invalid public URL')
        except ValueError as exc:
            raise ValueError(f'sources 的「{source[:80]}」不能用：{ACCEPTED}') from exc
