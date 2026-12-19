"""Perf review loop 2 only: what the new defensive parsing costs per real upstream body (no network).

    python3 pipeline/bench/bench_parse.py FILE.json [FILE.json ...]

For each recorded response: json.loads (loop 1) vs guards.loads (parse_float/parse_int hooks), guards.read_body
on an in-memory stream, and guards.scrub over the parsed object. Median of 7 runs after 1 warm-up.
"""
import io
import json
import pathlib
import statistics
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import guards  # noqa: E402


def med(f, n=7):
    f()
    xs = []
    for _ in range(n):
        t = time.perf_counter()
        f()
        xs.append(time.perf_counter() - t)
    return statistics.median(xs) * 1000


for path in sys.argv[1:]:
    raw = pathlib.Path(path).read_bytes()
    obj = json.loads(raw)
    a = med(lambda: json.loads(raw))
    b = med(lambda: guards.loads(raw))
    c = med(lambda: guards.read_body(io.BufferedReader(io.BytesIO(raw)), 120))
    d = med(lambda: guards.scrub(obj))
    print(f"{pathlib.Path(path).name}: {len(raw)} B | json.loads {a:.1f} ms | guards.loads {b:.1f} ms "
          f"({b / a:.2f}x) | read_body {c:.2f} ms | scrub {d:.1f} ms")
