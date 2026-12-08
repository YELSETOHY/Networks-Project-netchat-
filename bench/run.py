"""Performance benchmark for the chat server.

Run it against a running server (preferably one started with a throwaway
database, since it registers test users):

    python -m server --db data/bench.db
    python -m bench.run --url http://<server-ip>:8080

Sender and receiver clients run inside this one process, so every latency is
measured with a single clock: time the message was handed to the socket ->
time it was read from the recipient's socket. Running this on a second laptop
on the same Wi-Fi measures the real wireless path; running it on the server
machine measures the software alone (loopback).

Experiments:
  1. protocol   A (CHAT/1/WebSocket) vs B (HTTP long-poll): latency, bytes per message, burst throughput
  2. scale      latency and throughput as the number of concurrent clients grows
  3. group      group fan-out: time until the last member has the message, by group size
"""

import argparse
import asyncio
import json
import secrets
import statistics
import time
from datetime import datetime
from pathlib import Path

import aiohttp

from .clients import CLIENTS, get_token

RESULTS_DIR = Path(__file__).resolve().parent / "results"
PROTOCOL_NAMES = {"ws": "A: CHAT/1 over WebSocket", "http": "B: JSON over HTTP long-poll"}


def summarize(samples_ms: list[float]) -> dict:
    ordered = sorted(samples_ms)
    p95 = ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]
    return {
        "n": len(ordered),
        "mean": round(statistics.fmean(ordered), 2),
        "median": round(statistics.median(ordered), 2),
        "p95": round(p95, 2),
        "max": round(ordered[-1], 2),
    }


class Bench:
    def __init__(self, url: str, http: aiohttp.ClientSession):
        self.url = url.rstrip("/")
        self.http = http
        self.run_id = secrets.token_hex(2)
        self.user_count = 0

    async def new_client(self, protocol: str):
        self.user_count += 1
        name = f"bench{self.run_id}_{self.user_count}"
        token = await get_token(self.http, self.url, name, "bench-password")
        client = CLIENTS[protocol](self.http, self.url, token)
        await client.connect()
        client.name = name
        return client

    async def server_totals(self) -> dict:
        async with self.http.get(f"{self.url}/api/metrics") as res:
            return (await res.json())["totals"]

    @staticmethod
    async def close_all(clients) -> None:
        await asyncio.gather(*(c.close() for c in clients), return_exceptions=True)

    @staticmethod
    async def wait_for_cid(client, cid: str, timeout: float = 10.0) -> float:
        deadline = time.perf_counter() + timeout
        while True:
            received_at, message = await asyncio.wait_for(client.inbox.get(), deadline - time.perf_counter())
            if message["cid"] == cid:
                return received_at

    # Experiment 1

    async def protocol_comparison(self, messages: int, size: int, burst: int) -> list[dict]:
        rows = []
        body = "x" * size
        for protocol in ("ws", "http"):
            sender = await self.new_client(protocol)
            receiver = await self.new_client(protocol)
            await asyncio.sleep(0.5)

            before = await self.server_totals()
            latencies = []
            for i in range(messages):
                cid = f"p{i}-{secrets.token_hex(3)}"
                sent_at = time.perf_counter()
                await sender.send(f"u:{receiver.name}", body, cid=cid)
                received_at = await self.wait_for_cid(receiver, cid)
                latencies.append((received_at - sent_at) * 1000)
            after = await self.server_totals()
            wire_bytes = (after.get("bytes_in", 0) - before.get("bytes_in", 0)) + (
                after.get("bytes_out", 0) - before.get("bytes_out", 0)
            )

            started = time.perf_counter()
            cids = [f"b{i}-{secrets.token_hex(3)}" for i in range(burst)]
            for cid in cids:
                await sender.send(f"u:{receiver.name}", body, cid=cid)
            await self.wait_for_cid(receiver, cids[-1], timeout=60)
            burst_rate = burst / (time.perf_counter() - started)

            rows.append({
                "protocol": protocol,
                "latency_ms": summarize(latencies),
                "bytes_per_message": round(wire_bytes / messages),
                "payload_bytes": size,
                "burst_msgs_per_s": round(burst_rate),
            })
            await self.close_all([sender, receiver])
        return rows

    # Experiment 2

    async def scalability(self, protocol: str, sizes: list[int], per_client: int, interval: float) -> list[dict]:
        rows = []
        for n in sizes:
            clients = [await self.new_client(protocol) for _ in range(n)]
            await asyncio.sleep(0.5)
            latencies, elapsed = await self._ring_round(clients, per_client, interval)
            rows.append({
                "protocol": protocol,
                "clients": n,
                "messages": n * per_client,
                "latency_ms": summarize(latencies),
                "throughput_msgs_per_s": round(n * per_client / elapsed, 1),
            })
            await self.close_all(clients)
        return rows

    @staticmethod
    async def _ring_round(clients: list, per_client: int, interval: float) -> tuple[list[float], float]:
        """Every client sends `per_client` messages to the next one in the ring, all at once."""
        sent_at: dict[str, float] = {}
        latencies: list[float] = []

        async def talk(index: int) -> None:
            me, peer = clients[index], clients[(index + 1) % len(clients)]
            for k in range(per_client):
                cid = f"s{index}-{k}-{secrets.token_hex(2)}"
                sent_at[cid] = time.perf_counter()
                await me.send(f"u:{peer.name}", f"hello {k}", cid=cid)
                await asyncio.sleep(interval)

        async def listen(client) -> None:
            for _ in range(per_client):
                received_at, message = await client.inbox.get()
                latencies.append((received_at - sent_at[message["cid"]]) * 1000)

        started = time.perf_counter()
        await asyncio.wait_for(
            asyncio.gather(*(talk(i) for i in range(len(clients))), *(listen(c) for c in clients)), timeout=120
        )
        return latencies, time.perf_counter() - started

    # Experiment 3

    async def group_fanout(self, sizes: list[int], messages: int) -> list[dict]:
        rows = []
        for size in sizes:
            members = [await self.new_client("ws") for _ in range(size)]
            sender, others = members[0], members[1:]
            if size == 2:
                target = f"u:{others[0].name}"
            else:
                headers = {"Authorization": f"Bearer {sender.token}"}
                body = {"name": f"bench {size}", "members": [m.name for m in others]}
                async with self.http.post(f"{self.url}/api/groups", json=body, headers=headers) as res:
                    target = f"g:{(await res.json())['id']}"
            await asyncio.sleep(0.5)

            last_member, first_member = [], []
            for i in range(messages):
                cid = f"g{i}-{secrets.token_hex(3)}"
                sent_at = time.perf_counter()
                await sender.send(target, f"group message {i}", cid=cid)
                times = await asyncio.gather(*(self.wait_for_cid(m, cid) for m in others))
                last_member.append((max(times) - sent_at) * 1000)
                first_member.append((min(times) - sent_at) * 1000)

            rows.append({
                "members": size,
                "kind": "1:1 (baseline)" if size == 2 else "group",
                "first_ms": summarize(first_member),
                "last_ms": summarize(last_member),
            })
            await self.close_all(members)
        return rows


def to_markdown(setup: dict, results: dict) -> str:
    out = [f"# Benchmark results ({setup['started']})", ""]
    out.append(f"- Server: `{setup['url']}`  ·  runs from: {setup['where']}")
    out.append(f"- Payload {setup['size']} B · {setup['messages']} sequential messages per protocol · "
               f"burst of {setup['burst']} · scalability {setup['per_client']} msgs/client every "
               f"{int(setup['interval'] * 1000)} ms")
    out.append("")

    out.append("## 1. Protocol comparison")
    out.append("| Protocol | mean ms | median | p95 | max | bytes on wire / msg | burst msgs/s |")
    out.append("|---|---|---|---|---|---|---|")
    for r in results["protocol"]:
        lat = r["latency_ms"]
        out.append(f"| {PROTOCOL_NAMES[r['protocol']]} | {lat['mean']} | {lat['median']} | {lat['p95']} | "
                   f"{lat['max']} | {r['bytes_per_message']} | {r['burst_msgs_per_s']} |")
    out.append("")

    out.append("## 2. Scalability")
    out.append("| Protocol | clients | messages | mean ms | p95 ms | throughput msgs/s |")
    out.append("|---|---|---|---|---|---|")
    for r in results["scale"]:
        lat = r["latency_ms"]
        out.append(f"| {r['protocol']} | {r['clients']} | {r['messages']} | {lat['mean']} | {lat['p95']} | "
                   f"{r['throughput_msgs_per_s']} |")
    out.append("")

    out.append("## 3. Group fan-out (protocol A)")
    out.append("| members | kind | first member mean ms | last member mean ms | last member p95 ms |")
    out.append("|---|---|---|---|---|")
    for r in results["group"]:
        out.append(f"| {r['members']} | {r['kind']} | {r['first_ms']['mean']} | {r['last_ms']['mean']} | "
                   f"{r['last_ms']['p95']} |")
    return "\n".join(out) + "\n"


async def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark the chat server")
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--where", default="same machine as the server (loopback)",
                        help="free text describing where this ran, copied into the results")
    parser.add_argument("--messages", type=int, default=200)
    parser.add_argument("--size", type=int, default=64)
    parser.add_argument("--burst", type=int, default=500)
    parser.add_argument("--per-client", type=int, default=20)
    parser.add_argument("--interval", type=float, default=0.05)
    parser.add_argument("--scale", default="2,8,16,32,64")
    parser.add_argument("--groups", default="2,4,8,16,32")
    args = parser.parse_args()

    setup = {
        "started": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "url": args.url,
        "where": args.where,
        "size": args.size,
        "messages": args.messages,
        "burst": args.burst,
        "per_client": args.per_client,
        "interval": args.interval,
    }
    scale_sizes = [int(x) for x in args.scale.split(",")]
    group_sizes = [int(x) for x in args.groups.split(",")]

    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as http:
        bench = Bench(args.url, http)
        print("1/3 protocol comparison ...")
        protocol = await bench.protocol_comparison(args.messages, args.size, args.burst)
        print("2/3 scalability ...")
        scale = []
        for proto in ("ws", "http"):
            scale += await bench.scalability(proto, scale_sizes, args.per_client, args.interval)
        print("3/3 group fan-out ...")
        group = await bench.group_fanout(group_sizes, max(args.messages // 4, 20))

    results = {"setup": setup, "protocol": protocol, "scale": scale, "group": group}
    markdown = to_markdown(setup, results)
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (RESULTS_DIR / f"results-{stamp}.json").write_text(json.dumps(results, indent=2))
    (RESULTS_DIR / f"results-{stamp}.md").write_text(markdown)
    print()
    print(markdown)
    print(f"Saved to {RESULTS_DIR}/results-{stamp}.md")


if __name__ == "__main__":
    asyncio.run(main())
