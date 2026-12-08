"""Find the laptop's LAN address and build the join URL / QR code for phones."""

import io
import socket

import qrcode
import qrcode.image.svg


def lan_addresses() -> list[str]:
    found = []

    # Connecting a UDP socket sends nothing, but makes the OS pick the
    # interface it would route through, which is the Wi-Fi / hotspot one.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            found.append(probe.getsockname()[0])
    except OSError:
        pass

    try:
        for addr in socket.gethostbyname_ex(socket.gethostname())[2]:
            if addr not in found:
                found.append(addr)
    except OSError:
        pass

    usable = [a for a in found if not a.startswith("127.")]
    return usable or ["127.0.0.1"]


def join_urls(port: int, public_host: str | None = None) -> list[str]:
    hosts = [public_host] if public_host else lan_addresses()
    return [f"http://{host}:{port}/" for host in hosts]


def qr_svg(url: str) -> bytes:
    image = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buffer = io.BytesIO()
    image.save(buffer)
    return buffer.getvalue()


def qr_text(url: str) -> str:
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    buffer = io.StringIO()
    qr.print_ascii(out=buffer, invert=True)
    return buffer.getvalue()
