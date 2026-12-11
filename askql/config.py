"""Central, validated configuration. Everything is overridable by environment
variable (12-factor); see .env.example for the full list."""
from __future__ import annotations

import os
from dataclasses import dataclass

from .errors import ConfigError

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _raw(name: str) -> str | None:
    """ASKQL_* wins; ASK2DB_* and NL2Q_* still honoured (pre-rename deployments)."""
    if name in os.environ:
        return os.environ[name]
    if name.startswith("ASKQL_"):
        suffix = name[len("ASKQL_"):]
        if "ASK2DB_" + suffix in os.environ:
            return os.environ["ASK2DB_" + suffix]
        return os.environ.get("NL2Q_" + suffix)
    return None


def _get(name: str, default: str) -> str:
    raw = _raw(name)
    return default if raw is None else raw


def _int(name: str, default: int, lo: int = 0, hi: int = 10**9) -> int:
    raw = _raw(name)
    if raw is None or raw == "":
        return default
    try:
        val = int(raw)
    except ValueError as e:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from e
    if not lo <= val <= hi:
        raise ConfigError(f"{name} must be between {lo} and {hi}, got {val}")
    return val


def _float(name: str, default: float, lo: float = 0.0, hi: float = 1e9) -> float:
    raw = _raw(name)
    if raw is None or raw == "":
        return default
    try:
        val = float(raw)
    except ValueError as e:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from e
    if not lo <= val <= hi:
        raise ConfigError(f"{name} must be between {lo} and {hi}, got {val}")
    return val


def _bool(name: str, default: bool) -> bool:
    raw = _raw(name)
    if raw is None or raw == "":
        return default
    low = raw.strip().lower()
    if low in _TRUE:
        return True
    if low in _FALSE:
        return False
    raise ConfigError(f"{name} must be true/false, got {raw!r}")


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///demo.db"
    row_limit: int = 100
    query_timeout_s: float = 10.0
    max_retries: int = 2
    sample_rows: int = 0
    max_question_chars: int = 1000

    auth_enabled: bool = True
    anon_role: str = "analyst"  # role used only when auth is disabled
    keys_file: str = "keys.json"
    policy_file: str | None = "policy.json"

    rate_limit_per_min: int = 60  # 0 disables
    cache_ttl_s: int = 300  # 0 disables
    cache_size: int = 500
    history_turns: int = 4
    session_ttl_s: int = 1800

    audit_db: str = "audit.db"
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        s = cls(
            database_url=_get("ASKQL_DATABASE_URL", cls.database_url),
            row_limit=_int("ASKQL_ROW_LIMIT", cls.row_limit, 1, 10000),
            query_timeout_s=_float("ASKQL_QUERY_TIMEOUT_S", cls.query_timeout_s, 0.1, 600),
            max_retries=_int("ASKQL_MAX_RETRIES", cls.max_retries, 0, 5),
            sample_rows=_int("ASKQL_SAMPLE_ROWS", cls.sample_rows, 0, 5),
            max_question_chars=_int("ASKQL_MAX_QUESTION_CHARS", cls.max_question_chars, 10, 20000),
            auth_enabled=_bool("ASKQL_AUTH", cls.auth_enabled),
            anon_role=_get("ASKQL_ANON_ROLE", cls.anon_role),
            keys_file=_get("ASKQL_KEYS_FILE", cls.keys_file),
            policy_file=_get("ASKQL_POLICY_FILE", cls.policy_file) or None,
            rate_limit_per_min=_int("ASKQL_RATE_LIMIT_PER_MIN", cls.rate_limit_per_min, 0, 100000),
            cache_ttl_s=_int("ASKQL_CACHE_TTL_S", cls.cache_ttl_s, 0, 86400),
            cache_size=_int("ASKQL_CACHE_SIZE", cls.cache_size, 1, 100000),
            history_turns=_int("ASKQL_HISTORY_TURNS", cls.history_turns, 0, 20),
            session_ttl_s=_int("ASKQL_SESSION_TTL_S", cls.session_ttl_s, 60, 86400),
            audit_db=_get("ASKQL_AUDIT_DB", cls.audit_db),
            log_level=_get("ASKQL_LOG_LEVEL", cls.log_level).upper(),
        )
        if s.anon_role not in {"viewer", "analyst", "admin"}:
            raise ConfigError("ASKQL_ANON_ROLE must be viewer, analyst or admin")
        return s
