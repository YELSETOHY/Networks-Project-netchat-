# LAN Chat: Design Document

CSEN 503 Networks Project, Winter 2026 · Team: Yassin Khaled Ahmed Abdelaziz Elsetohy <span style="white-space:nowrap">(64-10815, T10)</span> · Baraa Khaled Mohamed Gad Mohamed <span style="white-space:nowrap">(64-12893, T12)</span> · Youssef Amr Fayek Saed Mohamed Ahmed <span style="white-space:nowrap">(64-23059, T11)</span> · Kenzy Ali Omar Ali <span style="white-space:nowrap">(64-10226, T23)</span>

## 1. Overview

- **Server:** one laptop runs it (Python 3, `asyncio` + `aiohttp`, SQLite).
- **Client:** each phone opens a mobile web app served by that laptop, so there is nothing to install.
- **One port (8080)** serves the client, **Protocol A** (`/ws`), **Protocol B** (`/lp/*`), the REST API for accounts and groups (`/api/*`), and the live `/dashboard`.
- **Folders:** `server/` (hub, storage, auth, metrics), `server/protocols/` (A, B), `client/` (web app, dashboard), `bench/` (load tests), `tests/` (33 tests).

## 2. Design decisions per layer

**Network and link layer**

- **Network:** all devices join one Wi-Fi network or the laptop's hotspot. The server binds `0.0.0.0:8080`.
- **Join URL and QR code:** the server prints both at start-up. To find its LAN IPv4, it "connects" a UDP socket to a non-routable address; the OS picks the outgoing interface and no packet is sent. If the detected address is wrong, `--public-host` overrides it.
- **No phone setup:** the client always connects back to the host it was loaded from.

**Transport layer**

- **TCP throughout:** reliable, ordered streams. A keeps one long-lived connection per phone, upgraded to WebSocket. B sends short HTTP/1.1 requests over keep-alive TCP.
- **One event loop, no locks.** Each session has its own outgoing queue and writer task, so a silent or slow phone never delays others.
- **Heartbeat:** the server sends `PING` every 3 s and the client answers `PONG`. A session silent for 8 s is closed, because airplane mode never sends a FIN. The connection count therefore drops within about 9 s. A closed tab is detected at once, through the WebSocket close frame or the `sendBeacon` bye.
- **Reconnect:** immediately on the browser `online` event, otherwise with backoff of 0.5, 1, 2, then 3 s. A client that hears nothing for 7 s treats the link as dead.

## 3. Application-layer protocols

Both protocols carry `{id, cid, from, to, ts, body}`:

- `to`: `u:<user>` or `g:<group id>`
- `id`: global, increasing server sequence number
- `cid`: random id chosen by the sending phone
- `ts`: server time in ms

**Protocol A: CHAT/1, a custom protocol in binary WebSocket messages**

- **Frame:** `COMMAND\n key:value\n … \n\n <body>`. Header values are percent-encoded. The body is raw UTF-8 whose size in **bytes** is the `len` header.
- **No escaping:** the body passes through unchanged, so Arabic, quotes, `\`, `|`, braces, a typed `\n` and real newlines all arrive exactly.
- **Batching:** `len` marks where each frame ends, so many frames can share one WebSocket message (used for backlog replay) and still be split correctly.

| Dir | Command | Headers | Meaning |
|---|---|---|---|
| C→S | `HELLO` | token, since, resume? | First frame: log in, send me everything after `since` |
| C→S | `SEND` / `PONG` / `BYE` | cid, to, len / ts / none | New message / heartbeat reply / leaving |
| S→C | `WELCOME` / `SYNCED` | user, sid / count, cursor | Accepted / backlog done, so the client flushes its outbox |
| S→C | `MSG` | id, cid, from, to, ts, len | A message for you |
| S→C | `ACK` / `ERR` | cid, id, ts / code, cid | Stored on disk / rejected (`auth`, `not_a_member`…) |
| S→C | `PING` `PRESENCE` `GROUP` | ts / user, online / id, name, members | Heartbeat, online status, new group |

- **Rules:** if the first frame is not `HELLO`, the server replies `ERR` and closes; each `SEND` gets exactly one `ACK` or `ERR`; a message is never echoed back to the socket that sent it.

**Protocol B: HTTP-LP/1, JSON over HTTP long-polling**

| Request | Body | Response |
|---|---|---|
| `POST /lp/connect` | `{since, resume?}` + Bearer token | `{sid, user, messages[]}` |
| `GET /lp/poll?sid=&since=` | none | Held up to 6 s until data arrives: `{messages[], events[]}` |
| `POST /lp/send` | `{sid, cid, to, body}` | `{ack:{cid,id,ts}}` or `422 {error}` |
| `POST /lp/pong`, `/lp/bye` | `{sid, ts}`, `{sid}` | `204` |

- **Framing:** JSON escaping (`\"`, `\\`, `\n`) carries special characters, and `Content-Length` delimits each message.
- **Rules:** one poll per session (a newer poll ends the older one); a `410` response makes the client reconnect; the client sends one message at a time, so order is kept.
- **No per-session queue:** each poll asks for "everything after `since`" from the database. A lost response is simply requested again.

**Difference between A and B**

| | A: CHAT/1 over WebSocket | B: HTTP long-polling |
|---|---|---|
| Connection | One persistent, full-duplex socket | Request/response; one poll is always waiting |
| Push | Writes a frame at any moment | Answers the waiting poll, then the client polls again |
| Format | Custom headers + raw length-prefixed body | JSON with escaping |
| Bytes per message | ~318 B (small frame headers) | ~1083 B (full HTTP headers on each request) |

## 4. Reliability: no loss and no duplicates

- **Outbox:** each message gets a random `cid` and waits in a `localStorage` outbox, shown as "sending…", until it is ACKed. After every reconnect the whole outbox is resent.
- **Deduplication:** the server stores messages with `UNIQUE(sender, cid)`. A resent `cid` returns the original row and is not delivered again.
- **Durable ACK:** the `ACK` is sent only after the SQLite commit (`synchronous=FULL`), so an ACKed message survives a restart.
- **Cursor:** each phone keeps `cursor`, the highest `id` seen, and reconnects with `since=cursor`. The server reads the backlog and registers the session without yielding, so nothing falls in between. The client ignores any `id` it already has.

## 5. Additional features

**F1: Registration and persistent storage**

- **What it does:** register and log in; a wrong password is rejected; full history on any device; nothing lost on restart.
- **How it works:** passwords are stored as `scrypt(password, random 16-byte salt)` and compared in constant time; the plaintext is never stored. Login returns a random 192-bit token, kept in the database (so it survives restarts) and in the phone's `localStorage` (automatic login). A new device connects with `since=0` and receives the whole history.
- **Known limits:** plain HTTP, so passwords and tokens can be sniffed on the LAN (HTTPS fixes this); tokens never expire; no password reset.

**F2: Group chat**

- **What it does:** creates named groups. Every member gets each message exactly once, offline members included. Group messages never appear in 1:1 chats.
- **How it works (main decision):** each group message is stored **once** (`to_group`), not once per member. At send time it is fanned out to the members' online sessions; offline members get it through the same cursor query (`… OR to_group IN (user's groups)`). The client files each message by its `to` field.
- **Known limits:** members are fixed when the group is created (no add or leave); every member sees the full group history; fan-out time grows with group size.

## 6. Monitoring

- **Dashboard (`/dashboard`, Server-Sent Events, refreshed every second):** active connections per protocol and online users; msgs/s and bytes/s in and out over a 5 s window; average heartbeat RTT and server handling time; duplicates dropped; a connection table and an event log.
- **Console:** logs every connect, disconnect and message.

## 7. Performance evaluation

**Method.** `python -m bench.run` runs clients for both protocols in one process, so one clock times each message from the moment it is sent until it is read from the recipient's socket. The payload is 64 B. For this run, the server and the benchmark shared one machine (loopback), so the numbers show the software cost; Wi-Fi adds airtime on top (re-run from a second laptop: see README).

**Metric 1: Protocol comparison.** One sender sends 200 messages one at a time to one receiver, per protocol. The burst column is 500 messages sent back to back.

| Protocol | Mean ms | Median | p95 | Bytes on wire/msg | Burst msgs/s |
|---|---|---|---|---|---|
| A: CHAT/1 over WebSocket | 0.49 | 0.43 | 0.93 | 318 | 2778 |
| B: JSON over HTTP long-poll | 0.61 | 0.56 | 0.84 | 1083 | 2186 |

- **Bytes:** B sends about 3.4× more per message, because every send and every poll carries full HTTP headers. A's frames add only a few bytes.
- **Latency:** B is slower because each send is a full HTTP request, and delivery has to complete the held poll instead of writing to an open socket.

**Metric 2: Scalability.** N clients form a ring; each sends 20 messages, one every 50 ms, to the next client.

| Clients | A mean / p95 ms | B mean / p95 ms | Msgs (all delivered) |
|---|---|---|---|
| 2 | 1.41 / 1.72 | 2.27 / 3.50 | 40 |
| 8 | 4.68 / 5.40 | 3.70 / 7.56 | 160 |
| 32 | 2.05 / 4.97 | 5.42 / 13.08 | 640 |
| 64 | 2.92 / 7.45 | 13.94 / 50.96 | 1280 |

- **Throughput:** no message was lost, and throughput matched the offered load (≈1170 msgs/s with A at 64 clients).
- **Latency:** A stays at 2–5 ms. B's tail grows with N, because every delivery ends one poll and needs a new HTTP request.

**Metric 3: Group fan-out vs 1:1 (feature comparison).** One sender sends 50 messages per size over A; the table shows when the first and last members received each one.

| Members | First member mean ms | Last member mean ms | Last member p95 ms |
|---|---|---|---|
| 2 (1:1 baseline) | 0.27 | 0.27 | 0.43 |
| 8 | 0.44 | 0.55 | 1.18 |
| 32 | 0.76 | 1.21 | 1.71 |

- **Result:** each message is one database write plus one queued frame per member, so the cost grows linearly with group size. Even a 32-member group adds only about 1 ms.
