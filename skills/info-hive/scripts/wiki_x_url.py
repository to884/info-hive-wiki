"""X と旧 Twitter の URL からポスト ID を取り出す。"""

import re
from urllib.parse import urlsplit


_HOSTS = {"x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"}
_POST_PATH = re.compile(r"/(?:[A-Za-z0-9_]{1,15}|i/web)/status/([1-9][0-9]{0,19})(?:/(?:photo|video)/[1-9][0-9]*)?/?")


def post_id(url: str) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or parts.netloc.lower() not in _HOSTS:
        return None
    match = _POST_PATH.fullmatch(parts.path)
    return match[1] if match else None


def canonical_url(post_id: str) -> str:
    return f"https://x.com/i/status/{post_id}"
