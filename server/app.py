"""Builds the aiohttp application: one process serves the web client, both
chat protocols, the REST API and the monitoring dashboard on a single port."""

import asyncio
import contextlib
import logging
from pathlib import Path

from aiohttp import web

from . import api, dashboard, netinfo
from .appkeys import ACCOUNTS, CONFIG, HUB, JOIN_URLS, METRICS, STOPPING
from .auth import Accounts
from .config import Config
from .hub import Hub
from .metrics import Metrics
from .protocols import http_poll
from .protocols.ws_chat import handle_ws
from .storage import Storage

CLIENT_DIR = Path(__file__).resolve().parent.parent / "client"


def create_app(config: Config) -> web.Application:
    app = web.Application()
    storage = Storage(config.db_path)
    metrics = Metrics()
    app[CONFIG] = config
    app[METRICS] = metrics
    app[ACCOUNTS] = Accounts(storage)
    app[HUB] = Hub(storage, metrics, config)
    app[JOIN_URLS] = netinfo.join_urls(config.port, config.public_host)
    app[STOPPING] = asyncio.Event()

    app.router.add_get("/", _page("index.html"))
    app.router.add_get("/dashboard", _page("dashboard.html"))
    app.router.add_static("/static/", CLIENT_DIR)
    app.router.add_get("/ws", handle_ws)
    app.router.add_routes(http_poll.routes())
    app.router.add_routes(api.routes())
    app.router.add_routes(dashboard.routes())

    app.on_response_prepare.append(http_poll.count_http_bytes)
    app.on_response_prepare.append(_no_cache)
    app.on_shutdown.append(_close_connections)
    app.cleanup_ctx.append(_background_tasks)
    return app


def _page(name: str):
    async def handler(request: web.Request) -> web.FileResponse:
        return web.FileResponse(CLIENT_DIR / name)
    return handler


async def _no_cache(request: web.Request, response: web.StreamResponse) -> None:
    # Phones cache aggressively; make sure they always load the current client.
    if request.path == "/" or request.path.startswith(("/static/", "/dashboard")):
        response.headers["Cache-Control"] = "no-cache"


async def _close_connections(app: web.Application) -> None:
    # Phones (WebSockets, held polls) and the dashboard (event stream) keep
    # connections open for as long as they can. Without this, Ctrl+C would wait
    # for them, up to the shutdown timeout. Close them so the server stops at
    # once; the phones keep retrying and reconnect when it starts again.
    app[STOPPING].set()
    app[HUB].close_all("server shutting down")


async def _background_tasks(app: web.Application):
    heartbeat = asyncio.create_task(app[HUB].run_heartbeat())
    yield
    heartbeat.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await heartbeat
    app[HUB].storage.close()


def print_banner(config: Config, urls: list[str]) -> None:
    print()
    print("  Chat server is running.")
    print(f"  Database: {config.db_path}")
    print()
    print("  Phones on the same Wi-Fi / hotspot open:")
    for url in urls:
        print(f"      {url}")
    print(f"  Server dashboard: {urls[0]}dashboard")
    print()
    try:
        print(netinfo.qr_text(urls[0]))
    except UnicodeEncodeError:
        # Some Windows consoles cannot draw the block characters.
        print("  (Scan the QR code on the dashboard page instead.)\n")


def run(config: Config) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    app = create_app(config)
    print_banner(config, app[JOIN_URLS])
    # _close_connections ends every long-lived request, so a short grace period is enough.
    web.run_app(app, host=config.host, port=config.port, print=None, shutdown_timeout=5.0)
