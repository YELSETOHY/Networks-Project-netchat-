"""Typed keys for the objects shared through the aiohttp application."""

import asyncio

from aiohttp import web

from .auth import Accounts
from .config import Config
from .hub import Hub
from .metrics import Metrics

CONFIG = web.AppKey("config", Config)
HUB = web.AppKey("hub", Hub)
ACCOUNTS = web.AppKey("accounts", Accounts)
METRICS = web.AppKey("metrics", Metrics)
JOIN_URLS = web.AppKey("join_urls", list)
STOPPING = web.AppKey("stopping", asyncio.Event)  # set when the server begins shutting down
