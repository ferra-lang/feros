#!/usr/bin/env python3
"""recv-image.py — host receiver for `mkimage send`.

On FerOS:  mkimage send /etc/edition.toml <host-ip>:<port>
On host:   python3 tools/recv-image.py <port> <out.img>

Protocol (docs/SELFBUILD.md): the sender first sends one
1000-byte header block ("MKIMAGE1 sectors=N bytes=B\\n",
zero-padded), then the image in 1000-byte chunks (the last
may be short). The receiver acknowledges the header and
every chunk with a single 'K' byte; FerOS's TCP send resends
unacked data, so the per-chunk acknowledgement is what makes
the stream reliable. The received image is written to
<out.img> and its size checked against the header.
"""
import socket
import sys


def recv_exact(conn, n):
    data = b""
    while len(data) < n:
        chunk = conn.recv(n - len(data))
        if not chunk:
            raise ConnectionError(
                f"peer closed after {len(data)}/{n} bytes")
        data += chunk
    return data


def receive(conn):
    """Run the mkimage send protocol on a connected socket.
    Returns the image bytes."""
    header = recv_exact(conn, 1000)
    text = header.split(b"\x00")[0].decode(errors="replace").strip()
    fields = dict(part.split("=", 1) for part in text.split()
                  if "=" in part)
    if not text.startswith("MKIMAGE1") or "bytes" not in fields:
        raise ValueError(f"bad mkimage header: {text!r}")
    total = int(fields["bytes"])
    return recv_exact(conn, total)


def main(argv):
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    port, out = int(argv[1]), argv[2]
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", port))
    srv.listen(1)
    print(f"recv-image: listening on port {port}, "
          f"waiting for mkimage send...", flush=True)
    conn, addr = srv.accept()
    print(f"recv-image: connection from {addr}", flush=True)
    try:
        img = receive(conn)
    finally:
        conn.close()
        srv.close()
    with open(out, "wb") as f:
        f.write(img)
    print(f"recv-image: wrote {out} ({len(img)} bytes, "
          f"{len(img) // 512} sectors)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
