"""Box-side pipeline service: auth, tmpfs lifecycle (image removed even on failure), no content in errors."""
import os

from fastapi.testclient import TestClient

from pipeline.service import create_app

KEY = "k" * 30
CANARY = "CANARY-77c1-STATEMENT"


class Runner:
    def __init__(self, fail=False):
        self.seen, self.fail = [], fail

    def run(self, path):
        assert os.path.exists(path) and path.startswith(str(self.tmp))
        self.seen.append(path)
        if self.fail:
            raise RuntimeError(f"boom with {CANARY}")
        return [{"label": "table", "bbox": [0, 0, 1, 1], "content": "x"}]


def client(tmp_path, fail=False):
    r = Runner(fail)
    r.tmp = tmp_path
    return TestClient(create_app(r, KEY, tmp_dir=str(tmp_path))), r


def test_requires_key(tmp_path):
    c, r = client(tmp_path)
    assert c.post("/parse", content=b"x").status_code == 401
    assert c.post("/parse", content=b"x", headers={"Authorization": "Bearer " + "z" * 30}).status_code == 401
    assert not r.seen


def test_image_removed_after_success_and_failure(tmp_path):
    c, r = client(tmp_path)
    assert c.post("/parse", content=b"img", headers={"Authorization": f"Bearer {KEY}"}).status_code == 200
    c2, r2 = client(tmp_path, fail=True)
    resp = c2.post("/parse", content=b"img", headers={"Authorization": f"Bearer {KEY}"})
    assert resp.status_code == 500 and CANARY not in resp.text
    assert list(tmp_path.iterdir()) == []            # nothing left on tmpfs either way


def test_docs_absent_and_short_key_refused(tmp_path):
    c, _ = client(tmp_path)
    assert c.get("/docs").status_code == 404
    import pytest
    with pytest.raises(RuntimeError):
        create_app(Runner(), "short")
