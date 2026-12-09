import asyncio
import sqlite3

import pytest

from bench.clients import SendError, WsClient, get_token
from tests.conftest import RunningServer

TRICKY = 'مرحبا "quotes" {braces} | pipe \\ backslash \\n \\t typed\nsecond line\tafter tab'
PROTOCOL_PAIRS = [("ws", "ws"), ("ws", "http"), ("http", "ws"), ("http", "http")]


async def wait_for(predicate, timeout=5.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.05)


async def collect(client, count, timeout=5.0):
    return [await client.receive(timeout) for _ in range(count)]


# Accounts

async def test_register_login_and_wrong_password(server, http):
    async with http.post(f"{server.base}/api/register", json={"username": "Alice", "password": "pw1234"}) as res:
        assert res.status == 201
        assert (await res.json())["username"] == "alice"
    async with http.post(f"{server.base}/api/register", json={"username": "alice", "password": "other1"}) as res:
        assert res.status == 409
    async with http.post(f"{server.base}/api/login", json={"username": "alice", "password": "pw1234"}) as res:
        assert res.status == 200
    async with http.post(f"{server.base}/api/login", json={"username": "alice", "password": "wrong"}) as res:
        assert res.status == 401


async def test_passwords_are_not_stored_in_plain_text(server, http):
    await get_token(http, server.base, "alice", "my-password")
    row = sqlite3.connect(server.db_path).execute("SELECT pw_salt, pw_hash FROM users").fetchone()
    assert b"my-password" not in row[0] + row[1]
    assert len(row[0]) == 16 and len(row[1]) == 32


# Direct messages

@pytest.mark.parametrize("sender_proto, receiver_proto", PROTOCOL_PAIRS)
async def test_direct_message_arrives_exactly_as_typed(connect, sender_proto, receiver_proto):
    alice = await connect("alice", sender_proto)
    bob = await connect("bob", receiver_proto)

    ack = await alice.send("u:bob", TRICKY)
    message = await bob.receive()

    assert message["body"] == TRICKY
    assert message["from"] == "alice" and message["to"] == "u:bob"
    assert message["id"] == ack["id"]


async def test_messages_only_reach_their_recipient(connect):
    alice, bob, carol = await connect("alice"), await connect("bob"), await connect("carol", "http")
    await alice.send("u:bob", "hi bob")
    await bob.send("u:alice", "hi alice")
    assert (await bob.receive())["body"] == "hi bob"
    assert (await alice.receive())["body"] == "hi alice"
    await asyncio.sleep(0.5)
    assert carol.drain() == []


async def test_burst_arrives_complete_and_in_order(connect):
    alice, bob = await connect("alice"), await connect("bob")
    futures = [await alice.send_nowait("u:bob", f"{i}", cid=f"burst-{i}") for i in range(1, 51)]
    await asyncio.gather(*futures)
    received = await collect(bob, 50)
    assert [m["body"] for m in received] == [str(i) for i in range(1, 51)]


async def test_simultaneous_senders_both_arrive(connect):
    alice, bob, carol = await connect("alice"), await connect("bob", "http"), await connect("carol")
    await asyncio.gather(bob.send("u:alice", "from bob"), carol.send("u:alice", "from carol"))
    bodies = {m["body"] for m in await collect(alice, 2)}
    assert bodies == {"from bob", "from carol"}


async def test_unknown_recipient_is_rejected(connect):
    alice = await connect("alice")
    with pytest.raises(SendError) as err:
        await alice.send("u:nobody", "hello?")
    assert err.value.code == "no_such_user"


# Reliability

@pytest.mark.parametrize("protocol", ["ws", "http"])
async def test_offline_recipient_gets_missed_messages_once(connect, protocol):
    alice = await connect("alice")
    bob = await connect("bob", protocol)
    await alice.send("u:bob", "before")
    assert (await bob.receive())["body"] == "before"
    await bob.close()

    for i in range(1, 4):
        await alice.send("u:bob", f"missed {i}")

    await bob.connect()  # resumes from its cursor, like the web client
    received = await collect(bob, 3)
    assert [m["body"] for m in received] == ["missed 1", "missed 2", "missed 3"]
    await asyncio.sleep(0.5)
    assert bob.drain() == []


async def test_resent_message_is_stored_and_delivered_once(connect):
    alice, bob = await connect("alice"), await connect("bob")
    first = await alice.send("u:bob", "only once", cid="same-cid")
    second = await alice.send("u:bob", "only once", cid="same-cid")
    assert first["id"] == second["id"]
    assert (await bob.receive())["body"] == "only once"
    await asyncio.sleep(0.5)
    assert bob.drain() == []


async def test_second_device_gets_full_history(connect):
    alice, bob = await connect("alice"), await connect("bob")
    for i in range(5):
        await alice.send("u:bob", f"m{i}")
    await bob.send("u:alice", "reply")

    bob_phone = await connect("bob", "http", since=0)
    await wait_for(lambda: bob_phone.inbox.qsize() == 6)
    assert [m["body"] for m in bob_phone.drain()] == ["m0", "m1", "m2", "m3", "m4", "reply"]


async def test_messages_survive_server_restart(server, connect, http):
    alice, bob = await connect("alice"), await connect("bob")
    for i in range(3):
        await alice.send("u:bob", f"kept {i}")
    await alice.close()
    await bob.close()

    await server.stop()
    await server.start()

    token = await get_token(http, server.base, "bob", "secret123")
    bob_again = WsClient(http, server.base, token)
    await bob_again.connect(since=0)
    received = await collect(bob_again, 3)
    await bob_again.close()
    assert [m["body"] for m in received] == ["kept 0", "kept 1", "kept 2"]


# Connections

async def test_silent_connection_is_dropped_and_others_keep_working(server, connect):
    alice = await connect("alice")
    bob = await connect("bob")
    await connect("ghost", answer_pings=False)
    await wait_for(lambda: len(server.hub.sessions) == 3)

    await wait_for(lambda: len(server.hub.sessions) == 2, timeout=4)
    assert "ghost" not in server.hub.online_users()

    await alice.send("u:bob", "still here")
    assert (await bob.receive())["body"] == "still here"


async def test_abrupt_close_does_not_disturb_others(server, connect):
    alice, bob, carol = await connect("alice"), await connect("bob"), await connect("carol")
    carol.ws._response.connection.transport.abort()  # yank the TCP connection, no close frame
    await wait_for(lambda: "carol" not in server.hub.online_users(), timeout=4)

    await alice.send("u:bob", "after carol left")
    assert (await bob.receive())["body"] == "after carol left"


async def test_vanished_http_client_times_out_from_its_last_request(tmp_path, http):
    # Pings are effectively off here, so each poll is held until poll_hold.
    # A phone that vanishes (airplane mode) right after a poll was answered
    # must be dropped idle_timeout after its last request, not after the
    # server finished answering it.
    server = RunningServer(tmp_path / "chat.db", ping_interval=3600, idle_timeout=2.0, poll_hold=1.8)
    await server.start()
    try:
        await asyncio.sleep(1.3)  # let the heartbeat's first round go by
        token = await get_token(http, server.base, "alice", "secret123")
        async with http.post(f"{server.base}/lp/connect", json={"since": 0},
                             headers={"Authorization": f"Bearer {token}"}) as res:
            sid = (await res.json())["sid"]
        started = asyncio.get_running_loop().time()
        async with http.get(f"{server.base}/lp/poll?sid={sid}&since=0") as res:
            assert res.status == 200  # held for poll_hold, then answered empty
        # The phone is gone now: no more polls, no pongs.
        await wait_for(lambda: sid not in server.hub.sessions, timeout=5)
        assert asyncio.get_running_loop().time() - started < 3.4
    finally:
        await server.stop()


async def test_server_stops_quickly_with_clients_connected(server, http, connect):
    await connect("alice", "ws")
    await connect("bob", "http")  # keeps a long-poll open
    async with http.get(f"{server.base}/api/metrics/stream") as dashboard:
        await dashboard.content.readuntil(b"\n\n")  # first snapshot received
        await asyncio.wait_for(server.stop(), timeout=4)


async def test_heartbeat_measures_round_trip_time(server, connect):
    await connect("alice")
    await connect("bob", "http")
    await wait_for(lambda: all(s.rtt_ms is not None for s in server.hub.sessions.values()), timeout=4)


# Groups

async def create_group(http, base, token, name, members):
    headers = {"Authorization": f"Bearer {token}"}
    async with http.post(f"{base}/api/groups", json={"name": name, "members": members}, headers=headers) as res:
        return res.status, await res.json()


async def test_group_message_reaches_every_member_only(server, http, connect):
    alice = await connect("alice")
    bob = await connect("bob", "http")
    carol = await connect("carol")
    dave = await connect("dave")

    status, group = await create_group(http, server.base, alice.token, "team", ["bob", "carol"])
    assert status == 201
    assert group["members"] == ["alice", "bob", "carol"]

    await alice.send(f"g:{group['id']}", "hello team")
    for member in (bob, carol):
        message = await member.receive()
        assert message["body"] == "hello team" and message["to"] == f"g:{group['id']}"

    await asyncio.sleep(0.3)
    assert dave.drain() == []
    with pytest.raises(SendError) as err:
        await dave.send(f"g:{group['id']}", "let me in")
    assert err.value.code == "not_a_member"


async def test_offline_group_member_gets_each_missed_message_once(server, http, connect):
    alice, bob, carol = await connect("alice"), await connect("bob"), await connect("carol", "http")
    _, group = await create_group(http, server.base, alice.token, "trio", ["bob", "carol"])
    await carol.close()

    for i in range(1, 4):
        await alice.send(f"g:{group['id']}", f"g{i}")
    await bob.send(f"g:{group['id']}", "g4")

    await carol.connect()
    received = await collect(carol, 4)
    assert [m["body"] for m in received] == ["g1", "g2", "g3", "g4"]
    await asyncio.sleep(0.5)
    assert carol.drain() == []


# Monitoring

async def test_metrics_report_connections_and_traffic(server, http, connect):
    alice, bob = await connect("alice"), await connect("bob", "http")
    await alice.send("u:bob", "count me")
    await bob.receive()

    async with http.get(f"{server.base}/api/metrics") as res:
        metrics = await res.json()
    assert metrics["active_connections"] == 2
    assert metrics["connections_by_protocol"] == {"ws": 1, "http": 1}
    assert metrics["totals"]["messages_in"] == 1
    assert metrics["totals"]["bytes_in"] > 0 and metrics["totals"]["bytes_out"] > 0
