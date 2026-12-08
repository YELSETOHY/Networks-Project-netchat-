# LAN Chat

A real-time messaging system for a local network, built for the CSEN 503 Networks project.
One laptop runs the server. Every team member's phone is a client: phones open a
mobile web app served by the laptop, so there is nothing to install.

The design document (3 pages) is in [`docs/design-document.pdf`](docs/design-document.pdf); its source is [`docs/DESIGN.md`](docs/DESIGN.md).

## Team and areas

Each member owns one part of the system and answers questions about it in the oral defense.

| Member | ID | Tutorial | Area | Main files |
|---|---|---|---|---|
| Yassin Khaled Ahmed Abdelaziz Elsetohy | 64-10815 | T10 | Network, transport, heartbeat, server lifecycle | `server/app.py`, `server/netinfo.py`, `server/config.py`, `server/hub.py` (attach, detach, heartbeat), `client/js/transport/base.js` |
| Baraa Khaled Mohamed Gad Mohamed | 64-12893 | T12 | Protocol A: CHAT/1 over WebSocket | `server/protocols/chat1.py`, `server/protocols/ws_chat.py`, `client/js/transport/chat1.js`, `client/js/transport/ws.js` |
| Youssef Amr Fayek Saed Mohamed Ahmed | 64-23059 | T11 | Protocol B: HTTP long-polling, no loss / no duplicates | `server/protocols/http_poll.py`, `server/storage.py` (messages), `client/js/transport/http.js`, `client/js/store.js` |
| Kenzy Ali Omar Ali | 64-10226 | T23 | Registration, groups, metrics, performance evaluation | `server/auth.py`, `server/api.py`, `server/metrics.py`, `server/dashboard.py`, `bench/`, `docs/DESIGN.md` §5–7 |

## Features

- **Two application-layer protocols**, both running at the same time. Each phone picks one at login and can switch at runtime by tapping the status pill.
  - **A: CHAT/1.** A custom text protocol with length-prefixed bodies, carried over WebSocket.
  - **B: HTTP-LP/1.** JSON over plain HTTP, using long-polling.
- **No message loss and no duplicates.**
  - Each message has a client-side outbox entry with a unique id.
  - The server deduplicates on that id.
  - It sends the ACK only after the message is on disk.
- **Automatic sync after reconnecting.** A phone coming back from airplane mode receives everything it missed, with no refresh.
- **Additional feature 1: registration and persistent storage.**
  - Passwords are hashed with scrypt.
  - Messages are kept in SQLite.
  - Logging in on a second device shows the full history.
- **Additional feature 2: group chat.** Offline members still receive each group message exactly once.
- **Live server dashboard** (`/dashboard`) showing connections, message and byte rates, round-trip time, a per-connection table and an event log.
- **Heartbeats.** These detect dead connections (for example, a phone in airplane mode) within about 9 seconds, without disturbing anyone else.

## Requirements

- Python 3.10 or newer on the laptop
- Any modern phone browser (Chrome, Safari, Samsung Internet)
- All devices on the same Wi-Fi network, or connected to the laptop's hotspot

## Running the server

```bash
pip install -r requirements.txt
python -m server
```

The server prints the address phones should open, together with a QR code:

```
  Phones on the same Wi-Fi / hotspot open:
      http://192.168.1.23:8080/
  Server dashboard: http://192.168.1.23:8080/dashboard
```

Options:

| Flag | Default | Meaning |
|---|---|---|
| `--port` | `8080` | TCP port for everything (web app, both protocols, API, dashboard) |
| `--db` | `data/chat.db` | SQLite file; delete it to start from scratch |
| `--public-host` | auto-detected | Address to advertise if the detected LAN IP is wrong (e.g. several network adapters) |
| `--host` | `0.0.0.0` | Interface to bind |

To restart the server, press Ctrl+C and run `python -m server` again. Ctrl+C closes every phone's connection right away. The phones show "Reconnecting…" and connect again by themselves once the server is back. Messages typed meanwhile wait in the phone's outbox and are sent then.

## Using it

1. On the laptop, open `http://localhost:8080/dashboard` and keep it visible.
2. On each phone, scan the QR code on the dashboard, or type the printed address.
3. Each member registers an account. Pick the protocol on the login screen.
4. Pick a user in the list to chat with. To create a group, tap **+ New group**.
5. On a phone, the **Send** button sends and Enter adds a new line. On a computer, Enter sends and Shift+Enter adds a new line.
6. Tap the green status pill next to your name to switch between protocol A and protocol B.

## Before the evaluation

- On every phone, set the screen timeout (auto-lock) to 10 minutes or more.
- Do a full run with the same laptop, phones and hotspot you will use on the day.
  - Some hotspots block devices from reaching each other ("client isolation"). If a phone cannot open the URL, try another network.
- **Windows:** allow Python through the firewall on *Private* networks the first time it asks. If you missed the prompt, go to Windows Defender Firewall → Allow an app.
- **macOS:** click *Allow* when asked about incoming connections.
- Register all accounts beforehand. Phones stay logged in, because the login token is saved on the phone and in the database.

## Project structure

```
server/                    Python server (asyncio + aiohttp)
  __main__.py              entry point: python -m server
  app.py                   builds the web app, routes, start-up banner
  config.py                settings and command-line flags
  hub.py                   sessions, routing, fan-out, heartbeat (protocol independent)
  storage.py               SQLite: users, tokens, groups, messages
  auth.py                  registration, login, scrypt password hashing
  metrics.py               counters and rates for the dashboard
  dashboard.py             /api/metrics, live stream (SSE), QR code
  api.py                   REST: register, login, users, groups
  netinfo.py               LAN address detection and QR code
  protocols/
    chat1.py               Protocol A codec (CHAT/1 frames)
    ws_chat.py             Protocol A endpoint: CHAT/1 over WebSocket (/ws)
    http_poll.py           Protocol B endpoints: JSON over HTTP long-polling (/lp/*)
client/                    Web client served to the phones
  index.html, css/app.css
  js/app.js                startup, login, UI events
  js/store.js              messages, conversations, outbox, deduplication
  js/views.js              rendering
  js/api.js                REST calls
  js/transport/base.js     reconnect logic shared by both protocols
  js/transport/chat1.js    Protocol A codec (browser side)
  js/transport/ws.js       Protocol A client
  js/transport/http.js     Protocol B client
  dashboard.html, js/dashboard.js, css/dashboard.css
bench/                     Performance benchmark + Python clients for both protocols
tests/                     Automated tests (pytest)
docs/                      Design document (PDF + Markdown source)
```

## The two protocols in short

**A: CHAT/1 over WebSocket.** Each frame is a command line, then `key:value` headers, then a blank line, then a body. The body is exactly `len` bytes of raw UTF-8:

```
SEND
cid:k3j9x2
to:u:bob
len:11

hello
world
```

**B: JSON over HTTP long-polling.** The client always keeps one `GET /lp/poll` open; the server answers it as soon as there is something to deliver. Messages are sent with `POST /lp/send`.

The design document has the full list of message types, the fields, the rules, and how A and B compare.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

There are 33 tests. They cover:

- the CHAT/1 codec;
- delivery in all four protocol combinations, including special characters;
- bursts and message ordering;
- offline catch-up;
- duplicate suppression;
- persistence across a server restart;
- heartbeat timeouts and abrupt disconnects, on both protocols;
- stopping the server quickly while phones are connected;
- groups;
- metrics.

## Benchmarks

The benchmark registers test users, so run it against a server that uses a separate database:

```bash
python -m server --db data/bench.db
```

Then, from a second terminal (or a second laptop on the same Wi-Fi, to include the wireless link):

```bash
python -m bench.run --url http://<server-ip>:8080 --where "second laptop over Wi-Fi"
```

It measures three things:

1. Protocol A vs B: latency, bytes per message and burst throughput.
2. Latency and throughput with 2 to 64 concurrent clients.
3. Group fan-out time compared with 1:1 messages.

Results are printed as Markdown tables and saved to `bench/results/`. To update the report, copy the new numbers into `docs/DESIGN.md` and rebuild the PDF:

```bash
python docs/build_pdf.py
```

This writes `docs/design.html` and, if Playwright is installed, the PDF as well. Without Playwright, open `docs/design.html` in Chrome and use Print → Save as PDF.
