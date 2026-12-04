"""X のポスト URL と、取り込んだ添付メディアの共通規約。"""

import re
from urllib.parse import urlsplit

MEDIA_MAX_BYTES = 20 * 1024 * 1024
VIDEO_NAME = re.compile(r"(?P<slug>[^/\\]+)-video-[1-4]-(?P<sha>[0-9a-f]{64})\.mp4")
IMAGE_NAME = re.compile(r"(?P<slug>[^/\\]+)-image-[1-4]-(?P<sha>[0-9a-f]{64})\.(?:jpg|png)")
IMAGE_SIGNATURES = {"jpg": b"\xff\xd8\xff", "png": b"\x89PNG\r\n\x1a\n"}
MEDIA_TYPES = {"jpg": "image/jpeg", "png": "image/png", "mp4": "video/mp4"}
MEDIA_NAMES = {"x_images": IMAGE_NAME, "x_videos": VIDEO_NAME}


_HOSTS = {"x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"}
_POST_PATH = re.compile(r"/(?:[A-Za-z0-9_]{1,15}|i/web)/status/([1-9][0-9]{0,19})(?:/(?:photo|video)/[1-9][0-9]*)?/?")


def is_mp4(data: bytes) -> bool:
    return 16 <= len(data) <= MEDIA_MAX_BYTES and data[4:8] == b"ftyp"


def matches_media_type(data: bytes, ext: str) -> bool:
    if ext == "mp4":
        return is_mp4(data)
    signature = IMAGE_SIGNATURES.get(ext)
    return signature is not None and data.startswith(signature)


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
