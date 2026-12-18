import re
from typing import Literal, Optional
from urllib.parse import parse_qs, urlparse, urlsplit, urlunparse

import requests

_URL_QUERY_RE = re.compile(r'(https?://[^\s\'"\)]+?)\?[^\s\'"\)]+')
_TRANSCODED_PATH_RE = re.compile(
    r'_(?:bluray|minihevc|prohevc|hevc)(?=/|\.|$)', re.IGNORECASE
)
_TRANSCODED_SUFFIX_TOKENS = ('bluray', 'minihevc', 'prohevc', 'hevc')


def is_transcoded_stream_url(url: str) -> bool:
    if not url or not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return False
    if _TRANSCODED_PATH_RE.search(parts.path or ''):
        return True
    if parts.query:
        qs = parse_qs(parts.query, keep_blank_values=False)
        for key, values in qs.items():
            if key.lower() != 'suffix':
                continue
            for val in values:
                val_lower = val.lower()
                if any(tok in val_lower for tok in _TRANSCODED_SUFFIX_TOKENS):
                    return True
    return False


def ensure_scheme(url: str, scheme: Literal['http', 'https']) -> str:
    return urlunparse(urlparse(url)._replace(scheme=scheme))


def compact_url(url: str) -> str:
    return url.split('?', 1)[0]


def compact_exc(exc: Exception) -> str:
    return _URL_QUERY_RE.sub(r'\1?<...>', repr(exc))


def is_http_status(exc: Optional[BaseException], code: int) -> bool:
    return (
        isinstance(exc, requests.HTTPError)
        and exc.response is not None
        and exc.response.status_code == code
    )
