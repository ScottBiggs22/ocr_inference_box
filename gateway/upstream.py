"""Client for the box-local pipeline service (loopback, separate key from vLLM's)."""
from __future__ import annotations

import httpx


class UpstreamError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class PipelineClient:
    def __init__(self, url: str, key: str, connect: float, read: float):
        self._c = httpx.AsyncClient(base_url=url, headers={"Authorization": f"Bearer {key}"},
                                    timeout=httpx.Timeout(read, connect=connect))

    async def parse(self, png: bytes, content_type: str, model: str) -> dict:
        try:
            r = await self._c.post("/parse", content=png, headers={"Content-Type": content_type},
                                   params={"model": model})
        except httpx.TimeoutException:
            raise UpstreamError("upstream_timeout") from None
        except httpx.HTTPError:
            raise UpstreamError("upstream_failed") from None
        if r.status_code != 200:
            raise UpstreamError("upstream_failed")      # upstream bodies are discarded, never relayed
        return r.json()

    async def aclose(self):
        await self._c.aclose()
