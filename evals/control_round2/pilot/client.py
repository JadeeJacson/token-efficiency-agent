"""Read-only client entry, launched in a new network and PID namespace per turn."""
import json
import os
import socket
import struct
import sys
import threading
from http.server import ThreadingHTTPServer

import accounting_meter_client as relay


def exchange(request, nonce):
    body = json.dumps(dict(nonce=nonce, request=request)).encode()
    if len(body) > relay.MAX_REQ:
        raise ValueError("oversized request")
    with socket.socket(socket.AF_UNIX) as link:
        link.settimeout(120)
        link.connect(relay.SOCKET)
        link.sendall(struct.pack("!I", len(body)) + body)
        status, length = struct.unpack("!II", relay.exact(link, 8))
        if length > 8 * 1024 * 1024:
            raise ValueError("oversized response")
        return status, relay.exact(link, length)


def main():
    if (not os.getuid() or {n for _, n in socket.if_nameindex()} != {"lo"}
            or not os.statvfs("/opt").f_flag & os.ST_RDONLY):
        raise RuntimeError("Missing client isolation")
    # The frozen container checked /sys/class/net. Do not mount host sysfs into
    # the namespace. Ask the kernel for this process's network interfaces.
    import accounting_live_client as live
    relay.exchange = exchange
    with ThreadingHTTPServer(("127.0.0.1", 18765), relay.Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        live.main()


if __name__ == "__main__":
    main()
