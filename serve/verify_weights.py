#!/usr/bin/env python3
"""Verify downloaded model files against serve/models.lock.json (pinned revision + checksums).

    python3 verify_weights.py <model-id> [--snapshot-dir DIR]

Without --snapshot-dir the pinned revision is downloaded with huggingface_hub
(public models only; no token is used or needed). Checks every locked file:
sha256 for LFS files, git blob SHA-1 for the rest (this covers the remote-code
.py files that --trust-remote-code would execute, so code that differs from
the reviewed revision fails). Refuses pickle-style weights and missing or
unexpected files. Exit 0 = verified.
"""
import hashlib
import json
import os
import sys

LOCK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models.lock.json")
BAD_EXT = (".bin", ".pt", ".pth", ".pkl", ".pickle", ".ckpt", ".gguf")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_blob_sha1(path):
    size = os.path.getsize(path)
    h = hashlib.sha1(b"blob %d\0" % size)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(model, snap):
    lock = json.load(open(LOCK))[model]
    ok = True
    expected = {f["path"] for f in lock["files"]}
    present = set()
    for root, _, files in os.walk(snap):
        for name in files:
            present.add(os.path.relpath(os.path.join(root, name), snap))
    for p in sorted(present - expected):
        if not p.startswith("."):
            print(f"  UNEXPECTED {p}")
            ok = False
    for p in sorted(present):
        if p.endswith(BAD_EXT):
            print(f"  FORBIDDEN weight format {p}")
            ok = False
    for f in lock["files"]:
        path = os.path.join(snap, f["path"])
        if not os.path.exists(path):
            print(f"  MISSING {f['path']}")
            ok = False
            continue
        if os.path.getsize(path) != f["size"]:
            print(f"  SIZE MISMATCH {f['path']}")
            ok = False
            continue
        good = (sha256(path) == f["sha256"]) if f["sha256"] else (git_blob_sha1(path) == f["git_oid"])
        print(f"  {'ok     ' if good else 'MISMATCH'} {f['path']}")
        ok &= good
    return ok


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    model = argv[1]
    snap = argv[argv.index("--snapshot-dir") + 1] if "--snapshot-dir" in argv else None
    lock = json.load(open(LOCK))
    if model not in lock:
        print(f"{model} is not in {LOCK}")
        return 2
    if snap is None:
        from huggingface_hub import snapshot_download
        snap = snapshot_download(model, revision=lock[model]["revision"])
    print(f"verifying {model} @ {lock[model]['revision']} in {snap}")
    good = verify(model, snap)
    print("VERIFIED" if good else "VERIFICATION FAILED")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
