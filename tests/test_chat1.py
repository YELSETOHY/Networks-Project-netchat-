import pytest

from server.protocols import chat1

TRICKY = 'مرحبا "quotes" {braces} | pipe \\ backslash \\n \\t typed\nreal newline\treal tab'


def test_body_round_trips_exactly():
    frames = chat1.decode_all(chat1.encode("SEND", {"cid": "a1", "to": "u:bob"}, TRICKY))
    assert len(frames) == 1
    assert frames[0].command == "SEND"
    assert frames[0].headers == {"cid": "a1", "to": "u:bob"}
    assert frames[0].text == TRICKY


def test_length_is_counted_in_bytes_not_characters():
    data = chat1.encode("MSG", {}, "سلام")
    assert b"len:8\n" in data


def test_several_frames_in_one_buffer_stay_separate():
    data = b"".join(chat1.encode("MSG", {"id": i}, f"message {i}\n\n") for i in range(5))
    frames = chat1.decode_all(data)
    assert [f.headers["id"] for f in frames] == ["0", "1", "2", "3", "4"]
    assert [f.text for f in frames] == [f"message {i}\n\n" for i in range(5)]


def test_header_values_cannot_break_the_frame():
    value = "line1\nline2: with colon % and spaces"
    frame = chat1.decode_all(chat1.encode("GROUP", {"name": value}))[0]
    assert frame.headers["name"] == value


def test_frame_without_body_has_no_len_header():
    assert chat1.encode("PING", {"ts": "1"}) == b"PING\nts:1\n\n"


@pytest.mark.parametrize(
    "data",
    [
        b"SEND\ncid:1",                  # header never terminated
        b"SEND\nlen:10\n\nshort",         # body shorter than len
        b"SEND\nlen:abc\n\n",             # len is not a number
        b"send\n\n",                      # command must be upper case
        b"SEND\nnot-a-header\n\n",        # header line without a colon
    ],
)
def test_malformed_frames_are_rejected(data):
    with pytest.raises(chat1.FrameError):
        chat1.decode_all(data)
