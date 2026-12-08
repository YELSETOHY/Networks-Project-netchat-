"""REST endpoints for accounts, the user list and groups (/api/...).

These are shared by both chat protocols. They handle setup actions only;
chat messages themselves travel over Protocol A or Protocol B.
"""

from aiohttp import web

from .appkeys import ACCOUNTS, HUB, METRICS
from .auth import AuthError, bearer_token, normalize_username
from .hub import Hub


async def register(request: web.Request) -> web.Response:
    data = await _json(request)
    try:
        token = await request.app[ACCOUNTS].register(data.get("username", ""), data.get("password", ""))
    except AuthError as exc:
        status = 409 if exc.code == "username_taken" else 400
        return _error(status, exc.code, exc.message)
    username = normalize_username(data.get("username", ""))
    request.app[METRICS].log(f"new account: {username}")
    return web.json_response({"token": token, "username": username}, status=201)


async def login(request: web.Request) -> web.Response:
    data = await _json(request)
    try:
        token = await request.app[ACCOUNTS].login(data.get("username", ""), data.get("password", ""))
    except AuthError as exc:
        return _error(401, exc.code, exc.message)
    return web.json_response({"token": token, "username": normalize_username(data.get("username", ""))})


async def logout(request: web.Request) -> web.Response:
    token = bearer_token(request.headers)
    if token:
        request.app[ACCOUNTS].logout(token)
    return web.Response(status=204)


async def me(request: web.Request) -> web.Response:
    user = _require_user(request)
    return web.json_response({"username": user})


async def users(request: web.Request) -> web.Response:
    _require_user(request)
    hub: Hub = request.app[HUB]
    online = hub.online_users()
    return web.json_response({
        "users": [{"username": name, "online": name in online} for name in hub.storage.usernames()]
    })


async def list_groups(request: web.Request) -> web.Response:
    user = _require_user(request)
    groups = request.app[HUB].storage.groups_of(user)
    return web.json_response({"groups": [g.as_dict() for g in groups]})


async def create_group(request: web.Request) -> web.Response:
    user = _require_user(request)
    hub: Hub = request.app[HUB]
    data = await _json(request)

    name = str(data.get("name", "")).strip()
    if not 1 <= len(name) <= 40:
        return _error(400, "bad_name", "Group name must be 1-40 characters")
    members = {normalize_username(m) for m in data.get("members", []) if isinstance(m, str)}
    members.discard(user)
    if not members:
        return _error(400, "no_members", "Pick at least one other member")
    unknown = sorted(m for m in members if not hub.storage.user_exists(m))
    if unknown:
        return _error(400, "no_such_user", f"Unknown users: {', '.join(unknown)}")

    group = hub.storage.create_group(name, user, sorted(members))
    hub.announce_group(group)
    hub.metrics.log(f"{user} created group '{name}' ({len(group.members)} members)")
    return web.json_response(group.as_dict(), status=201)


def routes() -> list[web.RouteDef]:
    return [
        web.post("/api/register", register),
        web.post("/api/login", login),
        web.post("/api/logout", logout),
        web.get("/api/me", me),
        web.get("/api/users", users),
        web.get("/api/groups", list_groups),
        web.post("/api/groups", create_group),
    ]


def _require_user(request: web.Request) -> str:
    user = request.app[ACCOUNTS].user_for(bearer_token(request.headers))
    if user is None:
        raise web.HTTPUnauthorized(
            text='{"error": {"code": "auth", "message": "Log in first"}}',
            content_type="application/json",
        )
    return user


async def _json(request: web.Request) -> dict:
    try:
        data = await request.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _error(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"error": {"code": code, "message": message}}, status=status)
