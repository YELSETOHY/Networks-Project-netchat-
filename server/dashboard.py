"""Monitoring endpoints behind the dashboard page.

    GET /api/metrics          one JSON snapshot
    GET /api/metrics/stream   the same snapshot pushed every second (Server-Sent Events)
    GET /api/server-info      join URL for phones
    GET /qr.svg               QR code of the join URL
"""

import asyncio
import contextlib
import json

from aiohttp import web

from . import netinfo
from .appkeys import HUB, JOIN_URLS, STOPPING


async def metrics(request: web.Request) -> web.Response:
    return web.json_response(_snapshot(request))


async def metrics_stream(request: web.Request) -> web.StreamResponse:
    response = web.StreamResponse(headers={
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
    })
    await response.prepare(request)
    stopping = request.app[STOPPING]
    # Runs until the dashboard tab closes (the write fails) or the server stops.
    with contextlib.suppress(ConnectionError):
        while not stopping.is_set():
            payload = json.dumps(_snapshot(request))
            await response.write(f"data: {payload}\n\n".encode())
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stopping.wait(), 1.0)
    return response


async def server_info(request: web.Request) -> web.Response:
    return web.json_response({"join_urls": request.app[JOIN_URLS]})


async def qr(request: web.Request) -> web.Response:
    return web.Response(body=netinfo.qr_svg(request.app[JOIN_URLS][0]), content_type="image/svg+xml")


def routes() -> list[web.RouteDef]:
    return [
        web.get("/api/metrics", metrics),
        web.get("/api/metrics/stream", metrics_stream),
        web.get("/api/server-info", server_info),
        web.get("/qr.svg", qr),
    ]


def _snapshot(request: web.Request) -> dict:
    hub = request.app[HUB]
    return hub.metrics.snapshot(hub)
