"""API keys: bkn_ocr_<keyid>_<token>; only argon2id(secret + pepper) is stored; plaintext shown once at mint."""
from __future__ import annotations

import json
import os
import secrets
import tempfile
import time
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

PREFIX = "bkn_ocr_"
_HASHER = PasswordHasher()                    # argon2id defaults
_DUMMY = _HASHER.hash("dummy-secret-for-constant-work")


def parse_key(presented: str) -> tuple[str, str] | None:
    """-> (keyid, full secret) or None when malformed."""
    if not presented.startswith(PREFIX):
        return None
    rest = presented[len(PREFIX):]
    keyid, sep, token = rest.partition("_")
    if not sep or len(keyid) != 12 or len(token) < 32 or any(c not in "0123456789abcdef" for c in keyid):
        return None
    return keyid, presented


class KeyStore:
    def __init__(self, path: Path, pepper: str):
        if len(pepper) < 32:
            raise ValueError("pepper must be >= 32 chars")
        self.path, self.pepper = Path(path), pepper
        self._keys: dict[str, dict] = {}
        self.reload()

    def reload(self) -> None:
        self._keys = json.loads(self.path.read_text()).get("keys", {}) if self.path.exists() else {}

    def _save(self) -> None:
        # atomic, 0600 (the qvac store is written non-atomically without chmod: recorded gap)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent or ".", prefix=".keys-")
        with os.fdopen(fd, "w") as f:
            json.dump({"keys": self._keys}, f, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def mint(self, scopes=("ocr",), ttl_sec: int = 24 * 3600, now: float | None = None) -> str:
        """Returns the plaintext key; it is never stored. Every key expires (ttl required)."""
        if ttl_sec <= 0:
            raise ValueError("every key must expire")
        keyid = secrets.token_hex(6)
        full = f"{PREFIX}{keyid}_{secrets.token_urlsafe(32)}"
        t = time.time() if now is None else now
        self._keys[keyid] = {"hash": _HASHER.hash(full + self.pepper), "scopes": list(scopes),
                             "created": t, "expires_at": t + ttl_sec, "revoked": False}
        self._save()
        return full

    def revoke(self, keyid: str) -> None:
        self._keys[keyid]["revoked"] = True
        self._save()

    def verify(self, presented: str, now: float | None = None) -> tuple[dict | None, str]:
        """-> (record or None, audit reason). Unknown ids still burn a dummy verify (no enumeration)."""
        parsed = parse_key(presented)
        if parsed is None:
            return None, "malformed_key"
        keyid, full = parsed
        rec = self._keys.get(keyid)
        try:
            _HASHER.verify(rec["hash"] if rec else _DUMMY, full + self.pepper)
            ok = rec is not None
        except (VerificationError, InvalidHashError):
            ok = False
        if not ok:
            return None, "unknown_key" if rec is None else "bad_secret"
        if rec["revoked"]:
            return None, "revoked_key"
        if (time.time() if now is None else now) >= rec["expires_at"]:
            return None, "expired_key"
        return {"keyid": keyid, "scopes": rec["scopes"]}, "ok"
