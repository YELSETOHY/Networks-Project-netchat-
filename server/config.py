"""Runtime settings for the chat server, filled from command-line flags."""

import argparse
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    host: str = "0.0.0.0"
    port: int = 8080
    db_path: str = "data/chat.db"
    public_host: str | None = None

    # Heartbeat: the server pings every session every `ping_interval` seconds.
    # A session that sends nothing for `idle_timeout` seconds is treated as dead.
    ping_interval: float = 3.0
    idle_timeout: float = 8.0

    # Longest time an HTTP long-poll request is held open with nothing to
    # return. In practice the ping every `ping_interval` seconds answers the
    # waiting poll sooner, and the client's next poll and PONG show it is alive.
    poll_hold: float = 6.0

    max_body_bytes: int = 16 * 1024
    sync_batch: int = 500
    max_queued_frames: int = 2000


def parse_args(argv=None) -> Config:
    parser = argparse.ArgumentParser(prog="python -m server", description="LAN chat server")
    parser.add_argument("--host", default=Config.host, help="interface to bind (default: all)")
    parser.add_argument("--port", type=int, default=Config.port)
    parser.add_argument("--db", dest="db_path", default=Config.db_path, help="SQLite database file")
    parser.add_argument(
        "--public-host",
        help="address phones should use, if the detected LAN address is wrong",
    )
    args = parser.parse_args(argv)
    return Config(host=args.host, port=args.port, db_path=args.db_path, public_host=args.public_host)
