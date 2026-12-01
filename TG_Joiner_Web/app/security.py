import hashlib
import hmac
import os
import re

import pyaes

USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,32}$")
MIN_PASSWORD = 12


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1,
                          maxmem=128 * 1024 * 1024, dklen=32)


def new_credentials(password: str):
    auth_salt, kdf_salt = os.urandom(16), os.urandom(16)
    return auth_salt, _scrypt(password, auth_salt), kdf_salt


def check_password(password: str, auth_salt: bytes, auth_hash: bytes) -> bool:
    return hmac.compare_digest(_scrypt(password, auth_salt), auth_hash)


def derive_key(password: str, kdf_salt: bytes) -> bytes:
    return _scrypt(password, kdf_salt)


def validate_password(pw: str):
    if len(pw) < MIN_PASSWORD:
        return ("pw.short", MIN_PASSWORD)
    if len(set(pw)) < 5:
        return ("pw.weak",)
    return None


class Vault:
    def __init__(self, key: bytes):
        self._ek = hmac.new(key, b"tgj-enc", hashlib.sha256).digest()
        self._mk = hmac.new(key, b"tgj-mac", hashlib.sha256).digest()

    def _ctr(self, nonce: bytes, data: bytes) -> bytes:
        counter = pyaes.Counter(initial_value=int.from_bytes(nonce, "big"))
        return pyaes.AESModeOfOperationCTR(self._ek, counter=counter).encrypt(data)

    def enc(self, text: str) -> bytes:
        nonce = os.urandom(16)
        body = b"\x01" + nonce + self._ctr(nonce, text.encode())
        return body + hmac.new(self._mk, body, hashlib.sha256).digest()

    def dec(self, blob: bytes) -> str:
        blob = bytes(blob)
        if len(blob) < 49 or blob[0] != 1:
            raise ValueError("Unable to decrypt data.")
        body, tag = blob[:-32], blob[-32:]
        if not hmac.compare_digest(tag, hmac.new(self._mk, body, hashlib.sha256).digest()):
            raise ValueError("Unable to decrypt data.")
        return self._ctr(body[1:17], body[17:]).decode()
