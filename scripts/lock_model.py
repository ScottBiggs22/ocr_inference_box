#!/usr/bin/env python3
"""Add/refresh a model's entry in serve/models.lock.json from the public HF API (laptop only, no token).

    python scripts/lock_model.py PaddlePaddle/PP-DocLayoutV3 [--revision SHA]

Records the commit, and per file: size, sha256 (LFS files) or git blob oid (everything else). Review the
diff before committing: the lock is the trust anchor that serve/verify_weights.py checks on the box.
"""
import json
import sys
import urllib.request
from pathlib import Path

LOCK = Path(__file__).resolve().parents[1] / "serve" / "models.lock.json"


def main(argv):
    model = argv[1]
    rev = argv[argv.index("--revision") + 1] if "--revision" in argv else None
    url = f"https://huggingface.co/api/models/{model}" + (f"/revision/{rev}" if rev else "") + "?blobs=true"
    d = json.load(urllib.request.urlopen(url, timeout=60))
    files = []
    for s in sorted(d["siblings"], key=lambda s: s["rfilename"]):
        lfs = s.get("lfs") or {}
        files.append({"path": s["rfilename"], "size": s["size"], "sha256": lfs.get("sha256"), "git_oid": s.get("blobId")})
    lock = json.loads(LOCK.read_text()) if LOCK.exists() else {}
    lock[model] = {"revision": d["sha"], "license": d.get("cardData", {}).get("license"), "files": files}
    LOCK.write_text(json.dumps(lock, indent=1) + "\n")
    print(f"locked {model} @ {d['sha']} ({len(files)} files, license={lock[model]['license']})")


if __name__ == "__main__":
    main(sys.argv)
