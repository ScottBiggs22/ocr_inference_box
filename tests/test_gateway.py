"""Security properties of the box-side gateway, with no GPU: auth, bounds, image validation, canary, surface."""
import io
import json
import logging

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from gateway.config import ConfigError, Settings
from gateway.keys import KeyStore
from gateway.main import create_app

PEPPER = "p" * 40
CANARY = "CANARY-9f3a71-ACCOUNT-0042"


def png(w=200, h=300) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), "white").save(b, "PNG")
    return b.getvalue()


class FakeUpstream:
    def __init__(self):
        self.calls = 0

    async def parse(self, data, ctype, model):
        self.calls += 1
        return {"blocks": [{"label": "table", "bbox": [0, 0, 1, 1], "content": CANARY, "extra": "dropped"}],
                "timings_ms": {"total": 5, "layout": 2, "vlm": 3}, "debug": "dropped"}


@pytest.fixture
def env(tmp_path):
    s = Settings(pepper=PEPPER, key_store_path=tmp_path / "keys.json", audit_log_path=tmp_path / "audit.jsonl",
                 pipeline_key="k" * 30, max_body_bytes=50_000, max_pixels=1_000_000)
    ks = KeyStore(s.key_store_path, PEPPER)
    up = FakeUpstream()
    c = TestClient(create_app(s, upstream=up, keystore=ks))
    return dict(c=c, ks=ks, up=up, s=s, key=ks.mint(), audit=s.audit_log_path)


def auth(k):
    return {"Authorization": f"Bearer {k}"}


def post(env, data=None, ctype="image/png", key=None, params=None):
    return env["c"].post("/v1/ocr/page", content=data if data is not None else png(), params=params,
                         headers={**auth(key or env["key"]), "Content-Type": ctype})


def audit(env):
    return [json.loads(x) for x in env["audit"].read_text().splitlines()]


def test_happy_path_and_response_allowlist(env):
    r = post(env)
    assert r.status_code == 200
    b = r.json()["blocks"][0]
    assert set(b) == {"label", "bbox", "content"} and "debug" not in r.json()
    assert audit(env)[-1]["event"] == "ok"


@pytest.mark.parametrize("hdr", [{}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer nope"},
                                 {"Authorization": "Bearer bkn_ocr_" + "0" * 12 + "_" + "x" * 40}])
def test_bad_credentials_get_generic_401_and_never_reach_upstream(env, hdr):
    r = env["c"].post("/v1/ocr/page", content=png(), headers={**hdr, "Content-Type": "image/png"})
    assert r.status_code == 401 and r.json() == {"error": "unauthorized"}
    assert "www-authenticate" in r.headers and env["up"].calls == 0
    assert audit(env)[-1]["event"] == "auth_fail"      # failed auth is audited


def test_wrong_secret_expired_revoked(env):
    ks = env["ks"]
    bad = env["key"][:-3] + "abc"
    assert post(env, key=bad).status_code == 401
    exp = ks.mint(ttl_sec=1, now=0)
    assert post(env, key=exp).status_code == 401
    k2 = ks.mint()
    ks.revoke(k2[8:20])
    assert post(env, key=k2).status_code == 401
    assert [a["reason"] for a in audit(env) if a["event"] == "auth_fail"] == ["bad_secret", "expired_key", "revoked_key"]


def test_unauthenticated_oversize_body_never_read_or_validated(env):
    r = env["c"].post("/v1/ocr/page", content=b"x" * 60_000, headers={"Content-Type": "image/png"})
    assert r.status_code == 401


def test_oversize_streamed_body_rejected(env):
    r = post(env, data=b"\x89PNG\r\n\x1a\n" + b"x" * 60_000)
    assert r.status_code == 413 and env["up"].calls == 0
    assert audit(env)[-1]["reason"] == "too_large"


def test_oversize_chunked_without_content_length(env):
    def gen():
        for _ in range(20):
            yield b"x" * 5000
    r = env["c"].post("/v1/ocr/page", content=gen(), headers={**auth(env["key"]), "Content-Type": "image/png"})
    assert r.status_code == 413 and env["up"].calls == 0


@pytest.mark.parametrize("data,ctype,reason", [
    (b"", "image/png", "empty_body"),
    (b"GIF89a" + b"0" * 100, "image/png", "bad_image"),
    (png(), "image/jpeg", "bad_image"),                       # type/magic mismatch
    (png(), "application/pdf", "bad_content_type"),
    (png(10, 10), "image/png", "bad_dimensions"),             # below min_dim
    (png(1500, 1500), "image/png", "bad_dimensions"),         # 2.25 MP > cap
    (png()[:-30], "image/png", "bad_image"),                  # truncated
])
def test_image_validation(env, data, ctype, reason):
    r = post(env, data=data, ctype=ctype)
    assert r.status_code in (400, 415) and env["up"].calls == 0
    assert audit(env)[-1]["reason"] == reason


def test_unknown_query_and_model_rejected(env):
    assert post(env, params={"foo": "1"}).status_code == 400
    assert post(env, params={"model": "gpt"}).status_code == 400
    assert env["up"].calls == 0


def test_docs_routes_absent(env):
    for p in ("/docs", "/redoc", "/openapi.json", "/metrics", "/readyz", "/slots"):
        assert env["c"].get(p).status_code == 404
    assert env["c"].get("/healthz").json() == {"status": "ok"}


def test_models_route_requires_auth(env):
    assert env["c"].get("/v1/models").status_code == 401
    assert env["c"].get("/v1/models", headers=auth(env["key"])).status_code == 200


def test_canary_content_never_in_audit_or_logs(env, caplog, tmp_path):
    caplog.set_level(logging.DEBUG)
    post(env)
    post(env, data=b"junk")
    blob = env["audit"].read_text() + caplog.text
    assert CANARY not in blob and "keys.json" not in blob
    allowed = {"ts", "event", "reason", "keyid", "status", "latency_ms", "bytes", "width", "height", "model",
               "blocks", "layout_ms", "vlm_ms"}
    assert all(set(a) <= allowed for a in audit(env))


def test_key_store_is_hashed_and_0600(env):
    raw = env["s"].key_store_path.read_text()
    assert env["key"] not in raw and "argon2id" in raw
    assert oct(env["s"].key_store_path.stat().st_mode & 0o777) == "0o600"


def test_config_fails_closed():
    with pytest.raises(ConfigError):
        Settings(host="0.0.0.0", pepper=PEPPER).validate()
    with pytest.raises(ConfigError):
        Settings(pepper="short").validate()
    with pytest.raises(ConfigError):
        Settings(pepper=PEPPER, pipeline_url="http://10.0.0.5:8090").validate()


def test_every_key_must_expire(env):
    with pytest.raises(ValueError):
        env["ks"].mint(ttl_sec=0)


def test_settings_from_env_reads_0600_secret_files(tmp_path, monkeypatch):
    pep, pk = tmp_path / "pepper", tmp_path / "pk"
    pep.write_text("p" * 40)
    pk.write_text("k" * 30)
    pep.chmod(0o600)
    pk.chmod(0o600)
    monkeypatch.setenv("GATEWAY_PEPPER_FILE", str(pep))
    monkeypatch.setenv("PIPELINE_API_KEY_FILE", str(pk))
    assert Settings.from_env().pepper == "p" * 40
    pep.chmod(0o644)                                  # group/world readable secret: refuse to start
    with pytest.raises(ConfigError):
        Settings.from_env()
