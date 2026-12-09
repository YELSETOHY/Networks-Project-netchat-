"""CHAT/1 codec: the custom framing used by Protocol A.

A frame is a command line, zero or more ``key:value`` header lines, a blank
line, and an optional body whose size in bytes is given by the ``len`` header:

    SEND\\n
    cid:k3j9x2\\n
    to:u:bob\\n
    len:11\\n
    \\n
    hello\\nworld

Header values are percent-encoded, so they can never contain a newline or a
colon that breaks parsing. The body is raw UTF-8 and is never escaped: the
receiver reads exactly ``len`` bytes. Because the length says where a frame
ends, several frames can be packed into one WebSocket message (the server does
this when replaying missed messages) and the receiver still splits them
correctly.
"""

import re
from dataclasses import dataclass, field
from urllib.parse import quote, unquote

NAME = "CHAT/1"
_COMMAND_RE = re.compile(r"^[A-Z]{2,12}$")
_MAX_HEADER_BYTES = 4096


class FrameError(ValueError):
    pass


@dataclass
class Frame:
    command: str
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")


def encode(command: str, headers: dict | None = None, body: bytes | str = b"") -> bytes:
    if isinstance(body, str):
        body = body.encode("utf-8")
    lines = [command]
    for key, value in (headers or {}).items():
        lines.append(f"{key}:{quote(str(value), safe='')}")
    if body:
        lines.append(f"len:{len(body)}")
    return ("\n".join(lines) + "\n\n").encode("utf-8") + body


def decode_all(data: bytes) -> list[Frame]:
    """Split a buffer into frames. Raises FrameError if it is malformed."""
    frames = []
    pos = 0
    while pos < len(data):
        head_end = data.find(b"\n\n", pos)
        if head_end < 0 or head_end - pos > _MAX_HEADER_BYTES:
            raise FrameError("frame header is incomplete or too long")
        try:
            command, *header_lines = data[pos:head_end].decode("utf-8").split("\n")
        except UnicodeDecodeError as exc:
            raise FrameError("frame header is not valid UTF-8") from exc
        if not _COMMAND_RE.fullmatch(command):
            raise FrameError(f"bad command {command!r}")

        headers = {}
        for line in header_lines:
            key, sep, value = line.partition(":")
            if not sep or not key:
                raise FrameError(f"bad header line {line!r}")
            headers[key] = unquote(value)

        length_text = headers.pop("len", "0")
        if not length_text.isdigit():
            raise FrameError("len must be a non-negative integer")
        length = int(length_text)

        body_start = head_end + 2
        body = data[body_start:body_start + length]
        if len(body) != length:
            raise FrameError("body is shorter than len")
        frames.append(Frame(command, headers, body))
        pos = body_start + length
    return frames
