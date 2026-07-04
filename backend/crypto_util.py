import base64
import hashlib
import os
from pathlib import Path

from cryptography.fernet import Fernet

from backend.config import get_data_dir

_KEY_FILE = None


def _key_file() -> Path:
    return get_data_dir() / ".key"


def _load_or_create_key() -> bytes:
    global _KEY_FILE
    data_dir = get_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    key_path = _key_file()
    if key_path.exists():
        return key_path.read_bytes()
    key = Fernet.generate_key()
    key_path.write_bytes(key)
    return key


def encrypt_text(plain: str) -> str:
    if not plain:
        return ""
    f = Fernet(_load_or_create_key())
    return f.encrypt(plain.encode("utf-8")).decode("utf-8")


def decrypt_text(cipher: str) -> str:
    if not cipher:
        return ""
    f = Fernet(_load_or_create_key())
    return f.decrypt(cipher.encode("utf-8")).decode("utf-8")


def mask_secret(value: str, visible: int = 4) -> str:
    if not value:
        return "—"
    if len(value) <= visible * 2:
        return value[:2] + "****"
    return value[:visible] + "****" + value[-visible:]
