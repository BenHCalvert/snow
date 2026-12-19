"""Small defenses shared by the pipeline's upstream clients (standard library only).

Upstream responses are untrusted: numbers may be out of range, text may be huge or carry log commands, and a server
may send a response (its status line and headers included) one byte at a time. These helpers keep that out of the
published JSON and the Actions log, and keep every request inside a wall-clock deadline.
"""
import json
import math
import threading
import time

TEXT_LIMIT = 200  # characters of upstream error text we pass on (specs T11)
MAX_INT = 2 ** 53  # larger integers lose precision in the browser (and 1e400 reads as Infinity there)


def finite(x):
    """True for a real, finite number (bools are not numbers here)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    return abs(x) <= MAX_INT if isinstance(x, int) else math.isfinite(x)


def scrub(obj):
    """A copy of `obj` with every non-finite float (NaN, inf) replaced by None, so the JSON we write stays strict."""
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        return obj if finite(obj) else None
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def _float(s):
    x = float(s)
    return x if math.isfinite(x) else None


def _int(s):
    x = int(s)
    return x if abs(x) <= MAX_INT else None


def loads(data):
    """json.loads, but NaN, Infinity and out-of-range numbers like 1e999 become None instead of non-finite floats."""
    return json.loads(data, parse_constant=lambda _: None, parse_float=_float, parse_int=_int)


def clean_text(s, limit=TEXT_LIMIT):
    """Upstream text made safe to log and publish: one line, no control characters, at most `limit` characters."""
    s = " ".join("".join(ch if ch.isprintable() else " " for ch in str(s)).split())
    return s if len(s) <= limit else s[:limit - 1] + "…"


def no_workflow_commands(text):
    """GitHub Actions treats a log line starting with `::` (or `##[`) as a command; make such lines plain text. A bare
    carriage return may start a new line in the log too, so it is turned into a line break first."""
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join("| " + ln if ln.lstrip().startswith(("::", "##[")) else ln for ln in lines)


def read_body(response, seconds, clock=time.monotonic):
    """Read a whole response body, giving up after `seconds` in total. A socket timeout alone only bounds each read,
    so a server that sends one byte at a time could otherwise keep a request open indefinitely."""
    end = clock() + seconds
    read = getattr(response, "read1", None) or response.read
    parts = []
    while True:
        if clock() > end:
            raise TimeoutError(f"response not complete after {seconds:.0f} s")
        chunk = read(65536)
        if not chunk:
            return b"".join(parts)
        parts.append(chunk)


def fetch_json(opener, request, seconds):
    """Open `request` and parse its JSON body, all within `seconds` of wall-clock time.

    A socket timeout only bounds each read, and urlopen reads the status line and headers line by line with no overall
    clock, so a server that trickles them (or a resolver that hangs) could hold the request past any deadline. The
    request runs in a daemon thread instead, and the caller stops waiting at the deadline. The abandoned thread ends
    when its socket times out or the server stops; it can't keep the process alive."""
    done = {}

    def work():
        try:
            with opener(request, timeout=seconds) as r:
                done["body"] = read_body(r, seconds)
        except BaseException as e:  # handed to the caller below
            done["error"] = e

    worker = threading.Thread(target=work, name="fetch_json", daemon=True)
    worker.start()
    worker.join(max(0.0, seconds))
    if worker.is_alive():
        raise TimeoutError(f"no complete response within {seconds:.0f} s")
    if "error" in done:
        raise done["error"]
    return loads(done["body"])
