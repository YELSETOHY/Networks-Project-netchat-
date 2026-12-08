"""Session registry and message routing.

The hub does not know about wire formats. Each protocol adapter wraps its
connection in a ``Session`` subclass, and the hub hands it plain events:

    {"type": "msg", "message": Message}
    {"type": "presence", "user": str, "online": bool}
    {"type": "group", "group": Group}
    {"type": "ping", "ts": str}

The adapter decides how to encode them (CHAT/1 frames or JSON).
"""

import asyncio
import logging
import secrets
import time
from collections import defaultdict

from .config import Config
from .metrics import Metrics
from .storage import Group, Message, Storage

log = logging.getLogger("chat")


class ChatError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class Session:
    protocol = "?"

    def __init__(self, user: str, addr: str | None):
        self.sid = secrets.token_urlsafe(12)
        self.user = user
        self.addr = addr or "?"
        self.connected_at = time.time()
        self.last_seen = time.monotonic()
        self.rtt_ms: float | None = None
        self.closed = False

    def touch(self) -> None:
        self.last_seen = time.monotonic()

    def idle_for(self) -> float:
        return time.monotonic() - self.last_seen

    def deliver(self, event: dict) -> None:
        raise NotImplementedError

    def shutdown(self) -> None:
        """Called once when the hub drops the session; stop any I/O."""

    def describe(self) -> dict:
        return {
            "sid": self.sid[:6],
            "user": self.user,
            "protocol": self.protocol,
            "addr": self.addr,
            "connected_s": round(time.time() - self.connected_at),
            "idle_s": round(self.idle_for(), 1),
            "rtt_ms": self.rtt_ms,
        }


class Hub:
    def __init__(self, storage: Storage, metrics: Metrics, config: Config):
        self.storage = storage
        self.metrics = metrics
        self.config = config
        self.sessions: dict[str, Session] = {}
        self._by_user: dict[str, set[Session]] = defaultdict(set)

    def online_users(self) -> set[str]:
        return set(self._by_user)

    # Connection lifecycle

    def attach(self, session: Session, replaces: str | None = None) -> None:
        was_online = session.user in self._by_user
        self.sessions[session.sid] = session
        self._by_user[session.user].add(session)
        self.metrics.totals["connections_opened"] += 1

        self._note(f"{session.user} connected via {session.protocol} from {session.addr}")
        if not was_online:
            self._broadcast({"type": "presence", "user": session.user, "online": True}, skip=session)

        # A phone that reconnects names its previous session, which is probably
        # dead (e.g. after airplane mode). Drop it now instead of waiting for
        # the heartbeat timeout, so the connection count stays accurate.
        old = self.sessions.get(replaces) if replaces else None
        if old is not None and old is not session and old.user == session.user:
            self.detach(old, "replaced by reconnect")

    def detach(self, session: Session, reason: str) -> None:
        if self.sessions.pop(session.sid, None) is None:
            return
        session.closed = True
        peers = self._by_user.get(session.user)
        if peers is not None:
            peers.discard(session)
            if not peers:
                del self._by_user[session.user]
        session.shutdown()
        self.metrics.totals["connections_closed"] += 1

        self._note(f"{session.user} disconnected ({session.protocol}, {reason})")
        if session.user not in self._by_user:
            self._broadcast({"type": "presence", "user": session.user, "online": False})

    def close_all(self, reason: str) -> None:
        """Drop every session, e.g. when the server is stopping."""
        for session in list(self.sessions.values()):
            self.detach(session, reason)

    # Messaging

    def submit(self, session: Session, cid: str, to: str, body: str) -> Message:
        started = time.perf_counter()
        self._validate(session.user, cid, to, body)
        message, is_new = self.storage.store_message(cid, session.user, to, body)
        if is_new:
            self._fan_out(message, origin=session)
            self.metrics.message_accepted((time.perf_counter() - started) * 1000)
            log.info("msg #%d %s -> %s (%d bytes)", message.id, message.sender, to, len(body.encode()))
        else:
            # The client resent something we already stored (its ACK was lost).
            # Acknowledge again, but do not deliver it a second time.
            self.metrics.duplicate_dropped()
        return message

    def recipients(self, message: Message) -> set[str]:
        kind, _, ref = message.to.partition(":")
        if kind == "u":
            return {message.sender, ref}
        return set(self.storage.group_members(int(ref)))

    def announce_group(self, group: Group) -> None:
        event = {"type": "group", "group": group}
        for member in group.members:
            for session in list(self._by_user.get(member, ())):
                session.deliver(event)

    def record_pong(self, session: Session, ts: str | None) -> None:
        try:
            rtt = time.monotonic() * 1000 - float(ts)
        except (TypeError, ValueError):
            return
        if 0 <= rtt < 60_000:
            session.rtt_ms = round(rtt, 1)
            self.metrics.rtt(rtt)

    async def run_heartbeat(self) -> None:
        """Ping every session periodically and drop the ones that went silent.

        A phone switched to airplane mode never closes its socket, so silence
        is the only signal we get. Healthy clients answer each ping, so any
        session quiet for longer than ``idle_timeout`` is gone.
        """
        last_ping = 0.0
        while True:
            await asyncio.sleep(1.0)
            for session in list(self.sessions.values()):
                if session.idle_for() > self.config.idle_timeout:
                    self.detach(session, "heartbeat timeout")

            if time.monotonic() - last_ping >= self.config.ping_interval:
                last_ping = time.monotonic()
                ping = {"type": "ping", "ts": f"{last_ping * 1000:.1f}"}
                for session in list(self.sessions.values()):
                    session.deliver(ping)

    # Internals

    def _validate(self, sender: str, cid: str, to: str, body: str) -> None:
        if not cid or len(cid) > 64:
            raise ChatError("bad_cid", "Every message needs a client id (cid) of at most 64 characters")
        if not isinstance(body, str) or not body.strip():
            raise ChatError("empty", "Message body is empty")
        if len(body.encode("utf-8")) > self.config.max_body_bytes:
            raise ChatError("too_large", f"Message body is over {self.config.max_body_bytes} bytes")

        kind, _, ref = (to or "").partition(":")
        if kind == "u":
            if not self.storage.user_exists(ref):
                raise ChatError("no_such_user", f"Unknown user {ref!r}")
        elif kind == "g":
            # isascii() matters: "²".isdigit() is True but int("²") fails.
            valid_id = ref.isascii() and ref.isdigit() and len(ref) <= 18
            if not valid_id or sender not in self.storage.group_members(int(ref)):
                raise ChatError("not_a_member", "You are not a member of that group")
        else:
            raise ChatError("bad_target", "Recipient must look like u:<name> or g:<group id>")

    def _fan_out(self, message: Message, origin: Session) -> None:
        # The sending session gets an ACK instead of its own message back;
        # the sender's other devices still receive a copy.
        event = {"type": "msg", "message": message}
        for user in self.recipients(message):
            for session in list(self._by_user.get(user, ())):
                if session is not origin:
                    session.deliver(event)

    def _broadcast(self, event: dict, skip: Session | None = None) -> None:
        for session in list(self.sessions.values()):
            if session is not skip:
                session.deliver(event)

    def _note(self, text: str) -> None:
        log.info("%s  [active connections: %d]", text, len(self.sessions))
        self.metrics.log(text)
