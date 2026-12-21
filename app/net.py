"""One TLS set-up for every request the server makes.

httpx builds a new one for each Client it is asked for, and for each httpx.get: it reads the whole list of
certificate authorities again, 0.3 s on this PC when it is idle and over a second when it is busy. A channel's
playlist is asked for every few seconds and each of its pieces is a request of its own, so every one of them
waited that long before anything was sent; so did every subtitle search, every translated batch and every piece
the English transcriber reads. Made once, a Client costs under a millisecond."""
import threading

import httpx

_lock = threading.Lock()
_tls = None


def tls():
    global _tls
    if _tls is None:
        with _lock:
            if _tls is None:
                _tls = httpx.create_ssl_context()
    return _tls


def client(**kw) -> httpx.Client:
    return httpx.Client(verify=tls(), **kw)


def get(url, **kw) -> httpx.Response:
    return httpx.get(url, verify=tls(), **kw)


def stream(method, url, **kw):
    return httpx.stream(method, url, verify=tls(), **kw)
