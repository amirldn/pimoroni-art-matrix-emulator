# Two host/device networking differences, smoothed over.
#
# 1. Deadlines on the real clock. fetch's timeouts and retry delay read
# time.ticks_ms(), which under the emulator's virtual clock runs faster than
# real time, while the network still takes real time. A 10 s timeout would
# fire after a fraction of a second, so give fetch the real clock.
#
# 2. Connecting.
# fetch.AsyncFetch._connect (vendor/artmatrix/modules/python/fetch.py) starts a
# non-blocking connect and goes straight on to write. On the device's lwIP a
# write to a still-connecting socket takes nothing and returns None, which
# _send_all treats as "try again next step". On macOS the same write raises
# ENOTCONN. So, in the emulator only, _connect waits (without blocking the
# frame loop) until the socket is writable before going on. Everything else
# is the firmware's own code.
import errno
import select
import socket

import fetch
import time
import tls

fetch.time = time._t  # the built-in time: real ticks, real seconds


def _connect(self):
    sock_family, sock_type, sock_proto, _, sock_addr = fetch.resolve(self._host, self._port)
    sock = socket.socket(sock_family, sock_type, sock_proto)
    sock.setblocking(False)
    try:
        try:
            sock.connect(sock_addr)
        except OSError as e:
            if e.errno != errno.EINPROGRESS:
                raise

        poller = select.poll()
        poller.register(sock, select.POLLOUT)
        while not poller.poll(0):
            self._check_deadline()
            yield

        if self._use_tls:
            context = tls.SSLContext(tls.PROTOCOL_TLS_CLIENT)
            context.verify_mode = tls.CERT_NONE
            sock = context.wrap_socket(sock, server_hostname=self._host, do_handshake_on_connect=False)
    except OSError:
        sock.close()
        raise

    self._sock = sock
    yield


fetch.AsyncFetch._connect = _connect
