"""Gateway app. Surface: POST /v1/ocr/page, GET /healthz, GET /v1/models. Nothing else (no docs routes)."""
from __future__ import annotations

import asyncio
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from gateway.audit import Audit
from gateway.config import Settings
from gateway.keys import KeyStore
from gateway.upstream import PipelineClient, UpstreamError
from gateway.validate import Rejected, validate_image

WWW_AUTH = {"WWW-Authenticate": 'Bearer realm="ocr"'}


def _err(status: int, code: str, headers=None) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status, headers=headers)   # generic: reason lives in audit only


async def _read_capped(request: Request, cap: int) -> bytes | None:
    """Stream the body and abort as soon as the cap is crossed (read-then-check lets callers exhaust memory)."""
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > cap:
        return None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > cap:
            return None
    return bytes(buf)


def create_app(settings: Settings, upstream=None, keystore: KeyStore | None = None) -> FastAPI:
    settings.validate()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    audit = Audit(settings.audit_log_path)
    keys = keystore or KeyStore(settings.key_store_path, settings.pepper)
    pipe = upstream or PipelineClient(settings.pipeline_url, settings.pipeline_key,
                                      settings.upstream_connect_timeout, settings.upstream_read_timeout)
    gate = asyncio.Semaphore(settings.max_concurrency)
    verify_pool = ThreadPoolExecutor(max_workers=settings.auth_verify_concurrency)   # bounds argon2 memory
    verify_gate = asyncio.Semaphore(settings.auth_verify_concurrency)

    async def authenticate(request: Request) -> tuple[dict | None, JSONResponse | None]:
        h = request.headers.get("authorization", "")
        scheme, _, cred = h.partition(" ")
        if scheme.lower() != "bearer" or not cred:
            audit.write("auth_fail", "missing_credential", status=401)
            return None, _err(401, "unauthorized", WWW_AUTH)
        async with verify_gate:
            rec, reason = await asyncio.get_running_loop().run_in_executor(verify_pool, keys.verify, cred.strip())
        if rec is None:
            audit.write("auth_fail", reason, status=401)       # failed auth IS audited (qvac gap closed)
            return None, _err(401, "unauthorized", WWW_AUTH)
        if "ocr" not in rec["scopes"] and "*" not in rec["scopes"]:
            audit.write("rejected", "missing_scope", keyid=rec["keyid"], status=403)
            return None, _err(403, "forbidden")
        return rec, None

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}            # liveness only; no upstream URLs, no versions (qvac /readyz leaked them)

    @app.get("/v1/models")
    async def models(request: Request):
        rec, bad = await authenticate(request)
        if bad:
            return bad
        return {"models": list(settings.allowed_models)}

    @app.post("/v1/ocr/page")
    async def ocr_page(request: Request):
        t0 = time.time()
        rec, bad = await authenticate(request)      # authentication BEFORE any body is read
        if bad:
            return bad
        keyid = rec["keyid"]
        q = dict(request.query_params)
        model = q.pop("model", settings.allowed_models[0])
        if q:
            audit.write("rejected", "bad_query", keyid=keyid, status=400)
            return _err(400, "bad_request")
        if model not in settings.allowed_models:
            audit.write("rejected", "model_not_allowed", keyid=keyid, model=model[:64], status=400)
            return _err(400, "bad_request")
        body = await _read_capped(request, settings.max_body_bytes)
        if body is None:
            audit.write("rejected", "too_large", keyid=keyid, status=413)
            return _err(413, "too_large")
        ctype = request.headers.get("content-type", "")
        try:
            w, h = validate_image(body, ctype, allowed_types=settings.allowed_content_types,
                                  max_pixels=settings.max_pixels, max_dim=settings.max_dim, min_dim=settings.min_dim)
        except Rejected as r:
            audit.write("rejected", r.reason, keyid=keyid, status=r.status, bytes=len(body))
            return _err(r.status, "bad_request")
        try:
            await asyncio.wait_for(gate.acquire(), settings.queue_wait_sec)
        except asyncio.TimeoutError:
            audit.write("busy", "queue_timeout", keyid=keyid, status=429)
            return _err(429, "busy", {"Retry-After": "10"})
        try:
            out = await pipe.parse(body, ctype.split(";")[0].strip(), model)
        except UpstreamError as e:
            audit.write("upstream_error", e.reason, keyid=keyid, status=502, bytes=len(body))
            return _err(502, "upstream_error")
        finally:
            gate.release()
        blocks = [{"label": str(b.get("label", ""))[:32], "bbox": b.get("bbox"), "content": b.get("content", "")}
                  for b in out.get("blocks", [])]                  # allowlisted shape only; nothing else is relayed
        timings = {k: out.get("timings_ms", {}).get(k) for k in ("layout", "vlm", "total")}
        ms = round((time.time() - t0) * 1000)
        audit.write("ok", "ok", keyid=keyid, status=200, latency_ms=ms, bytes=len(body), width=w, height=h,
                    model=model, blocks=len(blocks), layout_ms=timings["layout"], vlm_ms=timings["vlm"])
        return {"request_id": uuid.uuid4().hex, "model": model, "blocks": blocks,
                "timings_ms": {**timings, "gateway": ms}}

    return app


def app_from_env() -> FastAPI:        # uvicorn gateway.main:app_from_env --factory
    return create_app(Settings.from_env())
