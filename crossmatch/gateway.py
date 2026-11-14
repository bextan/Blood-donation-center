"""API layer, started three times: for donors, for staff and for hospitals.

Cross-cutting concerns only: routing, rate limit, load balancing, the web page. Each
gateway passes on only the identity header of its own users, so nobody from outside can
pretend to be staff.

    python -m crossmatch.gateway donors 7080 slots=7101 bookings=7101
"""
import http.client
import itertools
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PAGES = Path(__file__).parent / "pages"
IDENTITY = {"donors": "X-Token", "staff": "X-Staff", "hospitals": "X-Hospital"}


class RateLimit:
    """Token bucket per address."""

    def __init__(self, per_minute: int = 30):
        self.capacity, self.rate = per_minute, per_minute / 60
        self.state: dict[str, tuple[float, float]] = {}
        self.lock = threading.Lock()

    def allow(self, who: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self.lock:
            tokens, last = self.state.get(who, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - last) * self.rate)
            self.state[who] = (tokens - 1 if tokens >= 1 else tokens, now)
            return tokens >= 1


class Route:
    """The instances of one service, used in turn. `rename` replaces the first part of the address."""

    def __init__(self, target: str):
        ports, _, self.rename = target.partition("/")
        self.ports = [int(p) for p in ports.split(",")]
        self.turn = itertools.count()

    def forward(self, method: str, path: str, body: bytes, headers: dict) -> tuple[int, bytes]:
        start = next(self.turn)
        for n in range(len(self.ports)):
            con = http.client.HTTPConnection("127.0.0.1", self.ports[(start + n) % len(self.ports)], timeout=15)
            try:
                con.connect()
            except OSError:
                continue          # nothing was sent yet, so trying another instance is safe
            try:
                con.request(method, path, body, headers)
                answer = con.getresponse()
                return answer.status, answer.read()
            except OSError:
                break             # it may have been processed: do not send it twice
            finally:
                con.close()
        return 503, json.dumps({"error": "this part of the service is not available, please try later"}).encode()


def make_server(page: str, port: int, routes: dict[str, Route], limit: RateLimit | None):
    html = (PAGES / f"{page}.html").read_bytes()
    identity = IDENTITY[page]

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True

        def _answer(self, status: int, data: bytes, kind: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _run(self) -> None:
            body = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 10_000))
            if self.path == "/":
                return self._answer(200, html, "text/html; charset=utf-8")
            first, *rest = self.path.split("?")[0].strip("/").split("/")
            route = routes.get(first)
            if route is None:
                return self._answer(404, b'{"error": "no such address"}')
            if limit and self.command == "POST" and not limit.allow(self.client_address[0]):
                return self._answer(429, b'{"error": "too many requests, please wait a minute"}')
            # Only JSON: a foreign web page cannot send this type without being asked.
            if self.command == "POST" and self.headers.get("Content-Type") != "application/json":
                return self._answer(415, b'{"error": "JSON expected"}')
            headers = {"Content-Type": "application/json"}
            if self.headers.get(identity):
                headers[identity] = self.headers[identity]
            path = "/" + "/".join([route.rename or first, *rest])
            self._answer(*route.forward(self.command, path, body, headers))

        do_GET = do_POST = _run

        def log_message(self, *_):
            """Personal data does not belong in an access log."""

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(page: str, port: str, *routes: str) -> None:
    table = {name: Route(target) for name, target in (r.split("=") for r in routes)}
    make_server(page, int(port), table, RateLimit() if page == "donors" else None)
    print(f"{page} gateway up", flush=True)
    sys.stdin.read()


if __name__ == "__main__":
    main(*sys.argv[1:])
