"""LocalSecretBox: AES-GCM with a key derived from the deployment's secret key."""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from hargent.interfaces.secret_box import MASK

PREFIX = "v1:"


class LocalSecretBox:
    def __init__(self, secret_key: str) -> None:
        self._aead = AESGCM(hashlib.sha256(f"hargent-secret-box:{secret_key}".encode()).digest())

    def seal(self, plaintext: str) -> str:
        nonce = os.urandom(12)
        sealed = nonce + self._aead.encrypt(nonce, plaintext.encode(), None)
        return PREFIX + base64.urlsafe_b64encode(sealed).decode()

    def open(self, sealed: str) -> str:
        if not sealed.startswith(PREFIX):
            raise ValueError("Unknown secret format")
        raw = base64.urlsafe_b64decode(sealed[len(PREFIX) :])
        return self._aead.decrypt(raw[:12], raw[12:], None).decode()

    def mask(self, plaintext: str) -> str:
        return MASK + plaintext[-4:] if len(plaintext) > 8 else MASK


def is_masked(value: str) -> bool:
    return value.startswith(MASK)
