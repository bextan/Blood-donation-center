"""A tiny HTTP client for the demo, the tests and the measurements."""
import http.client
import json
import time


def call(port: int, method: str, path: str, body=None, **headers) -> tuple[int, dict]:
    con = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        con.request(method, path, json.dumps(body) if body is not None else None,
                    {"Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in headers.items()}})
        answer = con.getresponse()
        return answer.status, json.loads(answer.read())
    finally:
        con.close()


def wait_for(check, seconds: float = 10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(0.05)
    raise TimeoutError("this did not happen in time")
