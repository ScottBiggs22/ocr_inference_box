"""Environment-only configuration. Fails closed: a missing secret or a non-loopback bind refuses to start."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class ConfigError(RuntimeError):
    pass


def _file_secret(var: str, path_var: str, min_len: int) -> str:
    """Secrets come from a 0600 file (path in *_FILE) or, for tests, the env var itself; never argv."""
    p = os.environ.get(path_var)
    if p:
        f = Path(p)
        if not f.is_file():
            raise ConfigError(f"{path_var} points at a missing file")
        if f.stat().st_mode & 0o077:
            raise ConfigError(f"{p} must be mode 600")
        val = f.read_text().strip()
    else:
        val = os.environ.get(var, "")
    if len(val) < min_len:
        raise ConfigError(f"{var} (or {path_var}) missing or shorter than {min_len} chars")
    return val


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8080
    pepper: str = ""                       # mandatory (the qvac gateway's pepper is optional: its gap)
    key_store_path: Path = Path("keys.json")
    audit_log_path: Path = Path("audit.jsonl")
    pipeline_url: str = "http://127.0.0.1:8090"
    pipeline_key: str = ""
    allowed_models: tuple[str, ...] = ("paddleocr-vl",)
    max_body_bytes: int = 12 * 1024 * 1024
    max_pixels: int = 25_000_000           # ~ A4 at 400 dpi is 15 MP
    max_dim: int = 8000
    min_dim: int = 64
    max_concurrency: int = 4
    queue_wait_sec: float = 30.0
    upstream_connect_timeout: float = 5.0
    upstream_read_timeout: float = 600.0
    auth_verify_concurrency: int = 4
    allowed_content_types: tuple[str, ...] = field(default=("image/png", "image/jpeg"))

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        s = cls(
            host=e("GATEWAY_HOST", "127.0.0.1"), port=int(e("GATEWAY_PORT", "8080")),
            pepper=_file_secret("GATEWAY_PEPPER", "GATEWAY_PEPPER_FILE", 32),
            key_store_path=Path(e("GATEWAY_KEY_STORE", "keys.json")),
            audit_log_path=Path(e("GATEWAY_AUDIT_LOG", "audit.jsonl")),
            pipeline_url=e("PIPELINE_URL", "http://127.0.0.1:8090"),
            pipeline_key=_file_secret("PIPELINE_API_KEY", "PIPELINE_API_KEY_FILE", 24),
            allowed_models=tuple(x for x in e("ALLOWED_MODELS", "paddleocr-vl").split(",") if x),
            max_body_bytes=int(e("MAX_BODY_BYTES", str(12 * 1024 * 1024))),
            max_pixels=int(e("MAX_PIXELS", "25000000")), max_dim=int(e("MAX_DIM", "8000")),
            max_concurrency=int(e("MAX_CONCURRENCY", "4")),
        )
        s.validate()
        return s

    def validate(self) -> None:
        if self.host not in LOOPBACK:
            raise ConfigError(f"GATEWAY_HOST={self.host!r}: the gateway binds loopback only (reach it via the SSH tunnel)")
        from urllib.parse import urlparse
        if (urlparse(self.pipeline_url).hostname or "") not in LOOPBACK:
            raise ConfigError("PIPELINE_URL must be loopback")
        if len(self.pepper) < 32:
            raise ConfigError("pepper is mandatory (>= 32 chars)")
        if not self.allowed_models:
            raise ConfigError("ALLOWED_MODELS is empty")
