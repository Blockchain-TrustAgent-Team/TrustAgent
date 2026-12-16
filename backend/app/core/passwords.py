"""仅存储独立盐和 scrypt 结果。"""

import hashlib
import hmac
import secrets


def _derive(password: str, salt: bytes) -> str:
    return hashlib.scrypt(
        password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2
    ).hex()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt-v1${salt.hex()}${_derive(password, salt)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        version, salt, expected = encoded.split("$")
        return version == "scrypt-v1" and hmac.compare_digest(
            _derive(password, bytes.fromhex(salt)), expected
        )
    except ValueError:
        return False
