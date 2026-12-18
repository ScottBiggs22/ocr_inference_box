"""The box-side scripts: pack refuses decoys, hygiene self-test passes, weight verifier catches tampering."""
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def run(*cmd, env=None):
    return subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=ROOT)


def make_root(tmp_path):
    for d in ("serve", "gateway", "pipeline"):
        shutil.copytree(ROOT / d, tmp_path / d, ignore=shutil.ignore_patterns("__pycache__"))
    return tmp_path


def pack(tmp_path):
    import os
    env = dict(os.environ, PACK_ROOT=str(tmp_path))
    return run("bash", str(ROOT / "scripts" / "pack_for_box.sh"), "--dry-run", env=env)


def test_pack_dry_run_clean_on_real_serve_dir():
    r = run("bash", "scripts/pack_for_box.sh", "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "serve/models.lock.json" in r.stdout and ".env" not in r.stdout.replace(".env.", "")


@pytest.mark.parametrize("decoy,content", [
    (".env", "ANTHROPIC_API_KEY=x"), ("data/labels/x.json", "{}"), ("runs/a/metrics.json", "{}"),
    ("page.pdf", "x"), ("notes.txt", "sk-ant-api03-" + "A1b2C3d4E5f6G7h8I9j0" * 2),
    ("tok.txt", "hf_" + "aB3dE5gH7jK9mN1pQ3sT5vX7zA9cD1" * 2), (".vllm_key", "secret"),
])
def test_pack_refuses_decoys(tmp_path, decoy, content):
    root = make_root(tmp_path)
    p = root / "serve" / decoy
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    r = pack(root)
    assert r.returncode == 1 and "REFUSING TO PACK" in r.stdout, decoy


@pytest.mark.parametrize("where", ["gateway", "pipeline"])
def test_pack_refuses_decoys_in_service_dirs(tmp_path, where):
    root = make_root(tmp_path)
    (root / where / "audit.jsonl").write_text("{}")
    (root / where / "keys.json").write_text("{}")
    r = pack(root)
    assert r.returncode == 1 and "REFUSING TO PACK" in r.stdout


def test_pack_ships_services_but_not_tests_or_laptop_code():
    r = run("bash", "scripts/pack_for_box.sh", "--dry-run")
    assert r.returncode == 0
    for want in ("gateway/main.py", "pipeline/service.py", "serve/requirements-box.txt"):
        assert want in r.stdout
    for never in ("tests/", "src/", "evaluation/", "runs/", "synthetic_statements", "gateway/mint_key.py.bak"):
        assert never not in r.stdout, never


def test_pack_ignores_files_outside_allowlist(tmp_path):
    root = make_root(tmp_path)
    (root / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-api03-" + "A1b2C3d4E5f6G7h8I9j0" * 2)
    assert pack(root).returncode == 0           # .env is outside serve/, never in the manifest


def test_box_hygiene_self_test():
    r = run("bash", "serve/verify_box_t4.sh", "--self-test")
    assert r.returncode == 0 and "MISSED" not in r.stdout, r.stdout


def _fake_snapshot(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "serve"))
    import verify_weights as vw
    snap = tmp_path / "snap"
    snap.mkdir()
    weights = b"fake-weights" * 10
    code = b"print('reviewed code')\n"
    (snap / "model.safetensors").write_bytes(weights)
    (snap / "modeling.py").write_bytes(code)
    lock = {"m/x": {"revision": "r", "files": [
        {"path": "model.safetensors", "size": len(weights), "sha256": hashlib.sha256(weights).hexdigest(), "git_oid": "-"},
        {"path": "modeling.py", "size": len(code), "sha256": None,
         "git_oid": hashlib.sha1(b"blob %d\0" % len(code) + code).hexdigest()}]}}
    lp = tmp_path / "lock.json"
    lp.write_text(json.dumps(lock))
    monkeypatch.setattr(vw, "LOCK", str(lp))
    return vw, snap


def test_verify_weights_accepts_and_rejects(tmp_path, monkeypatch):
    vw, snap = _fake_snapshot(tmp_path, monkeypatch)
    assert vw.verify("m/x", str(snap)) is True
    (snap / "modeling.py").write_bytes(b"print('tampered code')\n")       # remote code swapped
    assert vw.verify("m/x", str(snap)) is False


def test_verify_weights_flags_pickles_and_extras(tmp_path, monkeypatch):
    vw, snap = _fake_snapshot(tmp_path, monkeypatch)
    (snap / "pytorch_model.bin").write_bytes(b"pickle")
    assert vw.verify("m/x", str(snap)) is False


def test_real_lock_has_checksums_and_no_pickles():
    lock = json.loads((ROOT / "serve" / "models.lock.json").read_text())
    for m, v in lock.items():
        assert len(v["revision"]) == 40
        # layout models ship Paddle-format weights (inference.pdiparams): sha256-pinned, documented risk
        weights = [f for f in v["files"] if f["path"].endswith((".safetensors", ".pdiparams"))]
        assert weights and all(f["sha256"] and len(f["sha256"]) == 64 for f in weights)
        assert not [f for f in v["files"] if f["path"].endswith((".bin", ".pt", ".pkl", ".ckpt"))]


def test_purge_local_dry_run_deletes_nothing(tmp_path):
    cache = ROOT / "runs" / "_cache"
    existed = cache.exists()
    r = run("bash", "scripts/purge_local.sh")
    assert r.returncode == 0 and "Dry run" in r.stdout
    assert cache.exists() == existed
