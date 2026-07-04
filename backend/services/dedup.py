import hashlib
import re
from typing import Optional


def simhash(text: str, bits: int = 64) -> str:
    tokens = re.findall(r"\w+", text.lower())
    if not tokens:
        return "0" * 16
    v = [0] * bits
    for token in tokens:
        h = int(hashlib.md5(token.encode()).hexdigest(), 16)
        for i in range(bits):
            if h & (1 << i):
                v[i] += 1
            else:
                v[i] -= 1
    fingerprint = 0
    for i in range(bits):
        if v[i] >= 0:
            fingerprint |= 1 << i
    return format(fingerprint, "016x")


def hamming_distance(a: str, b: str) -> int:
    ia, ib = int(a, 16), int(b, 16)
    x = ia ^ ib
    return bin(x).count("1")


def is_duplicate(title: str, content: str, existing_hashes: list[str], threshold: int = 3) -> bool:
    h = simhash(f"{title}\n{content}")
    for existing in existing_hashes:
        if hamming_distance(h, existing) <= threshold:
            return True
    return False
