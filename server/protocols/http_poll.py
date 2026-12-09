"""Protocol B: JSON over plain HTTP request/response, with long polling.

    POST /lp/connect   {since, resume?}      -> {sid, user, messages}
    GET  /lp/poll?sid=&since=                -> {messages, events}   (held until something happens)
    POST /lp/send      {sid, cid, to, body}  -> {ack: {cid, id, ts}}
    POST /lp/pong      {sid, ts}             -> 204
    POST /lp/bye       {sid}                 -> 204

HTTP cannot push, so the client always keeps one GET /lp/poll open. The server
holds it until there is something to return, then the client immediately
opens the next one.

Chat messages are not queued per session. Each poll says "give me everything
after id X" and the server reads that from the database. If a response is lost
on the way to the phone, the phone still has the old X and simply asks again,
so nothing can be skipped. Only short-lived events (ping, presence, new group)
are queued, and losing one of those is harmless.
"""

import asyncio
import json

from aiohttp import web

from ..appkeys import ACCOUNTS, HUB, METRICS
from ..auth import bearer_token
from ..hub import ChatError, Hub, Session

NAME = "HTTP-LP/1"
MAX_QUEUED_EVENTS = 200


class PollSession(Session):
    protocol = "http"

    def __init__(self, user: str, addr: str | None):
        super().__init__(user, addr)
        self.events: list[dict] = []
        self.wake = asyncio.Event()
        self.poll_generation = 0

    def deliver(self, event: dict) -> None:
        if self.closed:
            return
        if event["type"] != "msg":
            self.events.append(event_to_json(event))
            del self.events[:-MAX_QUEUED_EVENTS]
        self.wake.set()

    def shutdown(self) -> None:
        self.wake.set()


def event_to_json(event: dict) -> dict:
    kind = event["type"]
    if kind == "ping":
        return {"type": "ping", "ts": event["ts"]}
    if kind == "presence":
        return {"type": "presence", "user": event["user"], "online": event["online"]}
    if kind == "group":
        return {"type": "group", "group": event["group"].as_dict()}
    raise ValueError(f"unknown event {kind!r}")


async def connect(request: web.Request) -> web.Response:
    hub: Hub = request.app[HUB]
    user = request.app[ACCOUNTS].user_for(bearer_token(request.headers))
    if user is None:
        return _error(401, "auth", "Invalid or expired token")
    data = await _read_json(request)
    since = _to_int(data.get("since"))

    session = PollSession(user, request.remote)
    messages = hub.storage.messages_since(user, since, limit=hub.config.sync_batch)
    hub.attach(session, replaces=data.get("resume"))
    _count_delivered(hub, messages)
    return web.json_response({
        "proto": NAME,
        "sid": session.sid,
        "user": user,
        "messages": [m.as_dict() for m in messages],
    })


async def poll(request: web.Request) -> web.Response:
    hub: Hub = request.app[HUB]
    session = _lookup(hub, request.query.get("sid"))
    if session is None:
        return _error(410, "no_session", "Session expired, connect again")
    since = _to_int(request.query.get("since"))
    session.touch()

    # Only the newest poll of a session may wait; an older one still open
    # (e.g. after a network hiccup) returns empty and is ignored by the client.
    session.poll_generation += 1
    generation = session.poll_generation
    session.wake.set()

    loop = asyncio.get_running_loop()
    deadline = loop.time() + hub.config.poll_hold
    while True:
        session.wake.clear()
        superseded = generation != session.poll_generation
        messages = [] if superseded else hub.storage.messages_since(session.user, since, limit=hub.config.sync_batch)
        if messages or session.events or session.closed or superseded or loop.time() >= deadline:
            break
        try:
            await asyncio.wait_for(session.wake.wait(), deadline - loop.time())
        except asyncio.TimeoutError:
            pass

    if session.closed:
        return _error(410, "no_session", "Session closed, connect again")
    events = []
    if not superseded:
        events, session.events = session.events, []
    # No touch() here: the phone may have vanished while this poll was held
    # (airplane mode sends no FIN). Only requests that actually arrive count
    # as signs of life, so a dead phone times out as fast as on Protocol A.
    _count_delivered(hub, messages)
    return web.json_response({"messages": [m.as_dict() for m in messages], "events": events})


async def send(request: web.Request) -> web.Response:
    hub: Hub = request.app[HUB]
    data = await _read_json(request)
    session = _lookup(hub, data.get("sid"))
    if session is None:
        return _error(410, "no_session", "Session expired, connect again")
    session.touch()

    cid = str(data.get("cid", ""))
    try:
        message = hub.submit(session, cid, str(data.get("to", "")), data.get("body"))
    except ChatError as exc:
        return _error(422, exc.code, exc.message, cid=cid)
    return web.json_response({"ack": {"cid": cid, "id": message.id, "ts": message.ts}})


async def pong(request: web.Request) -> web.Response:
    hub: Hub = request.app[HUB]
    data = await _read_json(request)
    session = _lookup(hub, data.get("sid"))
    if session is None:
        return _error(410, "no_session", "Session expired, connect again")
    session.touch()
    hub.record_pong(session, data.get("ts"))
    return web.Response(status=204)


async def bye(request: web.Request) -> web.Response:
    # Sent with navigator.sendBeacon when the page closes, so no custom headers.
    hub: Hub = request.app[HUB]
    data = await _read_json(request)
    session = _lookup(hub, data.get("sid"))
    if session is not None:
        hub.detach(session, "client said bye")
    return web.Response(status=204)


async def count_http_bytes(request: web.Request, response: web.StreamResponse) -> None:
    """on_response_prepare hook: add the size of each /lp/ request and response to the metrics.

    Headers are counted too, since they are a real part of this protocol's cost.
    """
    if not request.path.startswith("/lp/"):
        return
    metrics = request.app[METRICS]
    request_line = len(request.method) + len(request.raw_path) + len(" HTTP/1.1\r\n") + 1
    request_headers = sum(len(k) + len(v) + 4 for k, v in request.raw_headers) + 2
    metrics.received(request_line + request_headers + (request.content_length or 0))

    status_line = len(f"HTTP/1.1 {response.status} {response.reason}\r\n")
    response_headers = sum(len(k) + len(v) + 4 for k, v in response.headers.items()) + 2
    metrics.sent(status_line + response_headers + (response.content_length or 0))


def routes() -> list[web.RouteDef]:
    return [
        web.post("/lp/connect", connect),
        web.get("/lp/poll", poll),
        web.post("/lp/send", send),
        web.post("/lp/pong", pong),
        web.post("/lp/bye", bye),
    ]


def _lookup(hub: Hub, sid) -> PollSession | None:
    session = hub.sessions.get(str(sid or ""))
    return session if isinstance(session, PollSession) and not session.closed else None


def _count_delivered(hub: Hub, messages: list) -> None:
    for _ in messages:
        hub.metrics.message_delivered()


async def _read_json(request: web.Request) -> dict:
    try:
        data = json.loads(await request.text() or "{}")
    except json.JSONDecodeError:
        raise web.HTTPBadRequest(
            text='{"error": {"code": "bad_json", "message": "Body is not JSON"}}',
            content_type="application/json",
        ) from None
    return data if isinstance(data, dict) else {}


def _error(status: int, code: str, message: str, **extra) -> web.Response:
    return web.json_response({"error": {"code": code, "message": message}, **extra}, status=status)


def _to_int(value, default: int = 0) -> int:
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return default
