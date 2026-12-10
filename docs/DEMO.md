# LAN Chat: 5-minute demo runbook

Keep the whole run under 5 minutes.

## Setup, done before the TA arrives

| What | Done |
|---|---|
| Laptop on the hotspot (from Phone 1), server running: `python -m server` | ☐ |
| Dashboard open on the laptop: `http://localhost:8080/dashboard`, on a screen the TA can see | ☐ |
| Every phone on the same hotspot, page open from the QR code on the dashboard | ☐ |
| Every phone: auto-lock set to 10 minutes or more | ☐ |
| Four accounts registered, and one group of three created (members: baraa, youssef, kenzy) | ☐ |
| Laptop firewall allows Python on *Private* networks, and the hotspot is set to *Private* in Windows; the hotspot does not isolate clients | ☐ |
| On Phones 2–4: airplane mode turns Wi-Fi off too (see "If something goes wrong") | ☐ |

## Who holds what

Two phones on each protocol, so the dashboard shows both kinds of connection from the start.
Change the protocol on the login screen, or tap the status pill at the top of the chat.

Phone 1 is also the hotspot: **never put Phone 1 in airplane mode**, or the whole network goes down.
Every airplane-mode step below uses another phone.

| Phone | Held by | Account | Protocol at the start |
|---|---|---|---|
| Phone 1 (Yassin's Galaxy A72, also the hotspot) | Member 1: Yassin | yassin | A (WebSocket) |
| Phone 2 (Baraa's phone) | Member 2: Baraa | baraa | A (WebSocket) |
| Phone 3 (Youssef's phone) | Member 3: Youssef | youssef | B (HTTP long-polling) |
| Phone 4 (Kenzy's phone) | Member 4: Kenzy | kenzy | B (HTTP long-polling) |
| Laptop | Yassin | (none) | Dashboard only |

## The run, in rubric order

For each item: who leads, what to tap, and what to point at on the dashboard.

| # | Rubric item | Leads | Phone and action | Point at on the dashboard | Target time |
|---|---|---|---|---|---|
| 1 | Connect, count on dashboard | Member 1 | All phones log in, one after another | *Active connections* goes up; *Connections* table shows A and B | 0:00 – 0:20 |
| 2 | Rejoin after closing the app | Member 1 | Phone 1 closes the browser, opens the page again: it logs in by itself | Count drops, then comes back; *Recent events* shows "disconnected" then "connected" | 0:20 – 0:40 |
| 3 | Offline sync, no refresh | Member 3 | Phone 3 to airplane mode; Phone 4 sends 3 numbered messages to youssef; airplane mode off | The missed messages appear without a refresh | 0:40 – 1:10 |
| 4 | Metrics | Member 4 | Anyone sends a few messages | *Messages / s*, *Throughput*, *Avg round-trip time* | 1:10 – 1:25 |
| 5 | Encapsulation | Member 2 | Phone 2 (A) sends the TA's test text (Arabic, quotes, `\|`, `\`, several lines) to Phone 3 (B), and Phone 3 sends it back | It arrives exactly, on both protocols | 1:25 – 1:45 |
| 6 | No loss | Member 3 | Same as item 3: point at messages 1, 2, 3 on Phone 3 | Every numbered message arrives, in order | 1:45 – 1:55 |
| 7 | No duplicates | Member 3 | Phone 3 in airplane mode types messages to kenzy, then goes back online | *Totals*: "duplicates dropped"; each message shows once | 1:55 – 2:20 |
| 8 | Simultaneous clients | Member 2 | All four phones send at the same moment | Four sessions active; all messages arrive | 2:20 – 2:35 |
| 9 | Bidirectional, only to the recipient | Member 2 | Phone 2 messages Phone 4, and Phone 4 replies; Phones 1 and 3 show nothing | (on the phones) | 2:35 – 2:50 |
| 10 | Distinct chat logs | Member 4 | Open two different conversations on Phone 4 | (on the phone) each chat has its own log | 2:50 – 3:00 |
| 11 | Two protocols | Member 3 | Phone 3 taps the status pill to switch B → A, then back to B | *Connections* table: the protocol column changes | 3:00 – 3:15 |
| 12 | Abrupt close | Member 1 | Phone 1 closes the tab, then swipes the "Undo" bar away (seen within about 1 s); Phone 2 airplane mode (seen after 5–9 s) | *Active connections* drops; *Recent events* shows "disconnected (ws, socket closed)", then after airplane mode "heartbeat timeout" | 3:15 – 3:35 |
| 13 | F1 register/login, hashed | Member 4 | Register a new account live | Show the hash in the database (command in Member 4's guide) | 3:35 – 3:55 |
| 14 | F1 second device has full history | Member 4 | Log in as kenzy on the laptop browser | The whole history appears | 3:55 – 4:10 |
| 15 | F1 server restart | Member 1 | Ctrl+C on the server, then type `python -m server` again | Phones reconnect by themselves; history is still there | 4:10 – 4:30 |
| 16 | F2 group of 3, offline member, never in 1:1 | Member 4 | Phone 4 sends to the group while member youssef (Phone 3) is in airplane mode; Phone 3 comes back | The group message arrives on Phone 3; it never shows in a 1:1 chat, and Phone 1 (yassin, not a member) gets nothing | 4:30 – 4:55 |

## Measured timings (from the rehearsal)

Rehearsed on 10 December 2026 with the demo laptop, Phone 1 as the hotspot, and a second phone.
The times come from a stopwatch script that reads `/api/metrics` every 0.1 s.

| Measurement | Protocol A | Protocol B |
|---|---|---|
| Airplane mode until the count drops (try 1 / 2 / 3) | 7.7 / 7.2 / 6.5 s | 8.2 / 8.6 / 7.3 s |
| Tab closed until the count drops | 1.0 s with the "Undo" bar swiped away (10.5 / 10.3 s if it is left) | 18.3 / 18.2 s |
| Server restarted until all phones are online again | 4.9 s | 4.6 s |
| Whole demo, start to finish | not timed yet: needs the full run with all four phones | |

What the numbers mean:

- **Airplane mode: all six are within the expected 5–9 s.** The server pings every 3 s and drops a session after 8 s of silence. It checks every second (`hub.run_heartbeat`).
- **Tab close on A.** Chrome on Android keeps a closed tab alive for about 10 s, while it shows "Undo". It sends the WebSocket close frame only after that.
  - The server's reason is "socket closed" either way, never "heartbeat timeout".
  - With the "Undo" bar swiped away, the count drops in about 1 s.
- **Tab close on B.** Mobile Chrome did not fire `pagehide` for the hidden tab, so the goodbye beacon to `/lp/bye` was not sent. The heartbeat removed the session about 8 s after Chrome's 10 s "Undo" delay.
  - So in the demo, the "seen at once" tab close is done on an A phone.
- **Server restart.** Measured from the server log, from starting `python -m server` to both phones being back.
  - It includes about 1 s of start-up and the phones' retry, which waits 3 s at most.
  - A message typed while the server was down was delivered in the same second the phones came back.

## If something goes wrong

| Problem | Do this |
|---|---|
| A phone cannot open the page | Check it is on the hotspot, not mobile data; type the address printed by the server |
| No phone can open the page | Windows marked the hotspot *Public*: set it to *Private* (Settings → Network & internet → Wi-Fi → the network), and allow Python on *Private* in Windows Firewall → Allow an app |
| The dashboard stopped updating | Reload the dashboard page |
| A phone shows "offline" for a long time | Toggle airplane mode off, or tap the status pill |
| A phone dropped out after its screen went off or the browser went to the background | Unlock it and bring the chat to the front: it reconnects by itself |
| Airplane mode on, but the count does not drop | The phone keeps Wi-Fi on in airplane mode: tap Wi-Fi off while in airplane mode once, and the phone remembers it |
| A closed tab takes about 10 s to show on the dashboard | Chrome is waiting for "Undo": swipe the "Undo" bar away |
| The up arrow brings back the wrong command in the server window | PowerShell shares its history between windows: type `python -m server` in full |
