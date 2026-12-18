"""Mint a throwaway gateway key (run on the LAPTOP; the box gets only the hash store + pepper file).

  python -m gateway.mint_key --store /path/keys.json --pepper-file /path/pepper --ttl-hours 8 --out /path/key
The plaintext key is written to --out (mode 600) and never printed.
"""
from __future__ import annotations

import argparse
import os
import secrets
from pathlib import Path

from gateway.keys import KeyStore


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--pepper-file", required=True, help="created (mode 600) if missing")
    ap.add_argument("--out", required=True, help="plaintext key goes here, mode 600")
    ap.add_argument("--ttl-hours", type=float, default=8.0)
    a = ap.parse_args()
    pf = Path(a.pepper_file)
    if not pf.exists():
        fd = os.open(pf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(48))
    pepper = pf.read_text().strip()
    key = KeyStore(Path(a.store), pepper).mint(ttl_sec=int(a.ttl_hours * 3600))
    fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key)
    print(f"minted key {key[8:20]} (expires in {a.ttl_hours}h); plaintext in {a.out}")


if __name__ == "__main__":
    main()
