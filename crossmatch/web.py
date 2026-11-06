"""A minimal JSON-over-HTTP service. Every domain service is built on it."""
import json
import re
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Problem(Exception):
    """An error the caller should see, with its HTTP status."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Service:
    def __init__(self, name: str):
        self.name = name
        self._routes = []
        self.route("GET", "/health")(lambda req: {"service": name, "status": "up"})

    def route(self, method: str, pattern: str):
        regex = re.compile("^" + re.sub(r"<(\w+)>", r"(?P<\1>[\\w-]+)", pattern) + "$")

        def register(fn):
            self._routes.append((method, regex, fn))
            return fn
        return register

    def handle(self, method: str, path: str, body: dict, headers) -> tuple[int, dict]:
        for wanted, regex, fn in self._routes:
            match = regex.match(path)
            if match and wanted == method:
                return 200, fn(Request(match.groupdict(), body, headers))
        raise Problem(404, "no such address")

    def serve(self, port: int) -> ThreadingHTTPServer:
        service = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True

            def _run(self) -> None:
                try:
                    size = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(size) or b"{}")
                    status, answer = service.handle(self.command, self.path.split("?")[0], body, self.headers)
                except Problem as exc:
                    status, answer = exc.status, {"error": str(exc)}
                except sqlite3.IntegrityError as exc:      # the guard in the database said no
                    status, answer = 409, {"error": str(exc)}
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    status, answer = 400, {"error": f"invalid request: {exc}"}
                except Exception as exc:
                    status, answer = 500, {"error": type(exc).__name__}
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _run

            def log_message(self, *_):
                """Personal data does not belong in an access log."""

        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def main(self, port: int) -> None:
        """Entry point of a service process."""
        self.serve(port)
        print(f"{self.name} up", flush=True)
        sys.stdin.read()  # ends when the process that started us closes the pipe


class Request:
    def __init__(self, params: dict, body: dict, headers):
        self.params, self.body, self.headers = params, body, headers

    def text(self, field: str, limit: int = 500) -> str:
        value = self.body.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise Problem(400, f"{field} must be a text of 1 to {limit} characters")
        return value.strip()

    def choice(self, field: str, options) -> str:
        value = self.text(field, 40)
        if value not in options:
            raise Problem(400, f"{field} must be one of {', '.join(options)}")
        return value

    def number(self, field: str) -> int:
        value = self.body.get(field)
        if not isinstance(value, int) or isinstance(value, bool):
            raise Problem(400, f"{field} must be a whole number")
        return value

    def _identity(self, header: str, who: str) -> str:
        """In production the gateway sets this header after signing the user in."""
        name = (self.headers.get(header) or "").strip()
        if not name:
            raise Problem(401, f"{who} is required")
        return name

    @property
    def staff(self) -> str:
        return self._identity("X-Staff", "a named member of staff")

    @property
    def hospital(self) -> str:
        return self._identity("X-Hospital", "the name of the hospital")
