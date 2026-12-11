"""API-key authentication. Keys are shown once at creation; only a SHA-256 hash
is stored (keys are 192-bit random, so a fast hash is appropriate)."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigError
from .policy import ROLE_LEVEL, ROLES


@dataclass(frozen=True)
class Principal:
    user: str
    role: str
    key_id: str = "-"

    def can(self, minimum_role: str) -> bool:
        return ROLE_LEVEL.get(self.role, -1) >= ROLE_LEVEL[minimum_role]


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class KeyStore:
    PREFIX = "askql_"
    # Pre-rename keys still verify (same stored hash): ask2db_... (Ask2DB era), nlq_... (NL2Query era)
    LEGACY_PREFIXES = ("ask2db_", "nlq_")

    def __init__(self, path: str):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._cache: dict | None = None
        self._mtime = 0.0

    # -- persistence ------------------------------------------------------
    def _load(self) -> dict:
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            return {"keys": []}
        if self._cache is None or mtime != self._mtime:
            try:
                self._cache = json.loads(self.path.read_text())
            except json.JSONDecodeError as e:
                raise ConfigError(f"Corrupt keys file {self.path}: {e}") from e
            self._mtime = mtime
        return self._cache

    def _save(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, self.path)
        if os.name == "posix":  # Windows ACLs are not POSIX modes; 0o600 open() above suffices there
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        self._cache, self._mtime = data, self.path.stat().st_mtime

    # -- operations -------------------------------------------------------
    def create(self, user: str, role: str, expires_days: int | None = None) -> str:
        """Create a key; returns the plaintext key (only time it is visible).

        `expires_days` (optional, positive) makes the key stop verifying after
        that many days; omit for a non-expiring key (pre-expiry keys in existing
        files have no `expires_at` and keep working)."""
        if role not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        if not user or len(user) > 64:
            raise ValueError("user must be 1-64 characters")
        if expires_days is not None and (not isinstance(expires_days, int) or expires_days < 1):
            raise ValueError("expires_days must be a positive integer")
        key_id = secrets.token_hex(4)
        secret = secrets.token_urlsafe(24)
        now = int(time.time())
        entry = {
            "id": key_id, "user": user, "role": role, "hash": _hash(secret),
            "created": now, "revoked": False,
        }
        if expires_days is not None:
            entry["expires_at"] = now + expires_days * 86400
        with self._lock:
            data = dict(self._load())
            data["keys"] = list(data.get("keys", [])) + [entry]
            self._save(data)
        return f"{self.PREFIX}{key_id}.{secret}"

    def verify(self, presented: str | None) -> Principal | None:
        if not presented or "." not in presented:
            return None
        for prefix in (self.PREFIX, *self.LEGACY_PREFIXES):
            if presented.startswith(prefix):
                break
        else:
            return None
        key_id, _, secret = presented[len(prefix):].partition(".")
        with self._lock:
            entries = self._load().get("keys", [])
        for k in entries:
            if k["id"] == key_id:
                ok = hmac.compare_digest(k["hash"], _hash(secret))
                expired = k.get("expires_at") is not None and time.time() > k["expires_at"]
                if ok and not k.get("revoked") and not expired:
                    return Principal(k["user"], k["role"], k["id"])
                return None
        _hash(secret)  # keep timing similar for unknown ids
        return None

    def revoke(self, key_id: str) -> bool:
        with self._lock:
            data = dict(self._load())
            hit = False
            keys = []
            for k in data.get("keys", []):
                if k["id"] == key_id:
                    k = {**k, "revoked": True}
                    hit = True
                keys.append(k)
            data["keys"] = keys
            if hit:
                self._save(data)
            return hit

    def list(self) -> list[dict]:
        now = time.time()
        with self._lock:
            return [
                {**{k: v for k, v in e.items() if k != "hash"},
                 "expired": e.get("expires_at") is not None and now > e["expires_at"]}
                for e in self._load().get("keys", [])
            ]
