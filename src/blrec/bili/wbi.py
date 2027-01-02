import hashlib
from typing import Any, List, Tuple


def extract_key(url: str) -> str:
    return url.rsplit("/", 1)[-1].rsplit(".", 1)[0]


def make_key(img_key: str, sub_key: str) -> str:
    # fmt: off
    MAPPING = [
        46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
        27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    ]
    key = (img_key + sub_key).encode()
    return bytes([key[n] for n in MAPPING]).decode()


def encode_value(value: str) -> str:
    chars = []

    for c in value:
        if c in "!'()*":
            continue
        if (c.isascii() and c.isalnum()) or c in "-_.~":
            chars.append(c)
        else:
            for b in c.encode():
                chars.append(f"%{b:02X}")

    return "".join(chars)


def build_query(key: str, ts: int, params: List[Tuple[str, Any]]) -> str:
    params.append(("wts", str(ts)))
    params.sort(key=lambda p: p[0])

    parts = []
    for name, value in params:
        parts.append(f"{name}={encode_value(str(value))}")
    query = "&".join(parts)

    sign = hashlib.md5((query + key).encode()).hexdigest()
    query += f"&w_rid={sign}"

    return query
