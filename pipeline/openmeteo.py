"""Thin Open-Meteo client: batched multi-location requests, a call budget, and retries (standard library only).

Open-Meteo's free tier allows about 600 calls a minute, 5,000 an hour, and 10,000 a day. A request counts as
more than one call when it asks for many variables or many days, so every request here is weighed first and
the client waits when a minute's budget would run over. The budget can also cap the calls a run may send and set
a deadline after which no request starts, so a slow or limiting upstream can't hold up the deploy.
"""
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

from guards import clean_text, fetch_json

FORECAST_API = "https://api.open-meteo.com/v1/forecast"
PREVIOUS_RUNS_API = "https://previous-runs-api.open-meteo.com/v1/forecast"
UA = {"User-Agent": "snow-within-reach/0.2 (+https://github.com/BenHCalvert/snow)"}

# Ask in GMT: the engine converts to each station's local *standard* time, which is what SNOTEL reports in.
COMMON = {"temperature_unit": "fahrenheit", "precipitation_unit": "inch", "timezone": "GMT"}


CAP_REACHED = "call cap reached"  # in the error text when the run's call cap stops a request


class OpenMeteoError(Exception):
    """A request that failed after retries, or one not worth retrying (the daily limit). `stop` means the rest of
    this run's requests would fail the same way (a daily or hourly limit, the run's call cap or deadline)."""

    def __init__(self, message, stop=False):
        super().__init__(clean_text(message))
        self.stop = stop


def call_weight(locations, variables, days):
    """How many API calls Open-Meteo counts for a request (more than 10 variables or 14 days costs extra)."""
    return locations * max(1.0, variables / 10) * max(1.0, days / 14)


class Budget:
    """Keeps the calls sent in any 60-second window under `per_minute`. Optionally caps the run's total at `cap`
    calls and stops starting requests `seconds` after it was made. Clock and sleep are injectable for tests."""

    def __init__(self, per_minute=400, clock=time.monotonic, sleep=time.sleep, cap=None, seconds=None):
        self.per_minute = per_minute
        self.clock = clock
        self.sleep = sleep
        self.cap = cap
        self.deadline = None if seconds is None else clock() + seconds
        self.sent = []  # (time, weight)
        self.total = 0.0

    def time_left(self):
        return math.inf if self.deadline is None else self.deadline - self.clock()

    def pause(self, seconds, sleep=None, why="out of time for this run"):
        """Sleep, unless that would run past the deadline (then give up instead)."""
        if not math.isfinite(seconds) or seconds > self.time_left():
            raise OpenMeteoError(why, stop=True)
        (sleep or self.sleep)(max(0.0, seconds))

    def wait_for(self, weight):
        if self.cap is not None and self.total + weight > self.cap:
            raise OpenMeteoError(f"{CAP_REACHED} ({self.total:.0f} of {self.cap:.0f} calls)", stop=True)
        while True:
            if self.time_left() <= 0:
                raise OpenMeteoError("out of time for this run", stop=True)
            now = self.clock()
            self.sent = [(t, w) for t, w in self.sent if now - t < 60]
            used = sum(w for _, w in self.sent)
            if not self.sent or used + weight <= self.per_minute:
                self.sent.append((now, weight))
                self.total += weight
                return
            self.pause(max(0.5, 60 - (now - self.sent[0][0])))


def meters(ft):
    """Feet to whole meters, halves rounded up like the browser's Math.round (web/src/forecast.ts openMeteoUrl), so
    Refresh asks for the same elevation the scheduled job does. Python's round() rounds halves to even."""
    return math.floor(ft * 0.3048 + 0.5)


def location_params(stations):
    """Comma-separated coordinates. Elevation (meters) makes Open-Meteo downscale temperature to the station."""
    return {
        "latitude": ",".join(f"{s['lat']:.4f}" for s in stations),
        "longitude": ",".join(f"{s['lon']:.4f}" for s in stations),
        "elevation": ",".join(str(meters(s["elev"])) for s in stations),
    }


FORECAST_HOURLY = "precipitation,temperature_2m,wind_speed_10m,wind_gusts_10m,wind_direction_10m"


def forecast_query(stations, models, past_days=1, forecast_days=8):
    """Hourly precipitation, temperature, and 10 m wind for every model. past_days=1 and 8 forecast days cover
    today and the next 6 full local days even though the clock is GMT. 5 variables x 8 models = ~4 calls a
    station."""
    return {**location_params(stations), "hourly": FORECAST_HOURLY, "models": ",".join(models),
            "past_days": past_days, "forecast_days": forecast_days, "wind_speed_unit": "mph", **COMMON}


def history_query(stations, models, start, end, leads=5):
    """What each model forecast 1..`leads` days ahead, for every hour from `start` to `end` (ISO dates)."""
    hourly = [f"precipitation_previous_day{n}" for n in range(1, leads + 1)] + ["temperature_2m_previous_day1"]
    return {**location_params(stations), "hourly": ",".join(hourly), "models": ",".join(models),
            "start_date": start, "end_date": end, **COMMON}


def query_weight(q):
    n_loc = q["latitude"].count(",") + 1
    n_vars = len(q["hourly"].split(",")) * len(q["models"].split(","))
    if "start_date" in q:
        days = (date.fromisoformat(q["end_date"]) - date.fromisoformat(q["start_date"])).days + 1
    else:
        days = q.get("past_days", 0) + q.get("forecast_days", 7)
    return call_weight(n_loc, n_vars, days)


def _read_error(e):
    try:
        return clean_text(json.loads(e.read(65536).decode()).get("reason", ""))
    except Exception:
        return ""


def _retry_after(e):
    """The wait a 429 asks for, in seconds; None when the header is missing or not a usable number (negative, NaN,
    infinite or an HTTP date), so the caller uses its own default instead of raising on it."""
    try:
        s = float(e.headers.get("Retry-After"))
    except Exception:
        return None
    return s if math.isfinite(s) and s >= 0 else None


def get(url, query, budget, tries=4, backoff=5.0, timeout=120, opener=urllib.request.urlopen, sleep=time.sleep):
    """GET with retries and exponential backoff. Returns a list with one response per location, in order.

    `timeout` bounds each attempt as a whole in wall-clock time (status line, headers and body), and no attempt runs
    past the budget's deadline. Waits never run past it either.
    A daily or hourly limit, the run's call cap and the deadline raise at once with `stop` set."""
    full = f"{url}?{urllib.parse.urlencode(query)}"
    weight = query_weight(query)
    last = None
    for i in range(tries):
        budget.wait_for(weight)
        wait = 0
        try:
            body = fetch_json(opener, urllib.request.Request(full, headers=UA), min(timeout, budget.time_left()))
            return body if isinstance(body, list) else [body]
        except urllib.error.HTTPError as e:
            reason = _read_error(e)
            last = f"HTTP {e.code}: {reason or e.reason}"
            if any(w in reason.lower() for w in ("daily", "hourly")):
                raise OpenMeteoError(last, stop=True) from e  # won't clear within this run
            if e.code in (400, 404):
                raise OpenMeteoError(last) from e  # retrying won't help
            if e.code == 429:
                wait = _retry_after(e) or 60  # minutely limit: wait out the window
                if wait > 120:
                    raise OpenMeteoError(f"{last} (retry after {wait:.0f} s)", stop=True) from e
        except Exception as e:  # timeouts, resets, bad JSON
            last = f"{type(e).__name__}: {e}"
        if i < tries - 1:
            for pause in (wait, backoff * 3 ** i):
                if pause:
                    budget.pause(pause, sleep, why=f"{last}; out of time for this run")
    raise OpenMeteoError(last or "request failed")


def same_place(station, response, tolerance=0.5):
    """Open-Meteo echoes each location's coordinates (snapped to its grid). False if they are clearly another
    station's. A response without coordinates (an error object) can't be checked and passes."""
    if not isinstance(response, dict):
        return False
    lat, lon = response.get("latitude"), response.get("longitude")
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return True
    return abs(lat - station["lat"]) <= tolerance and abs(lon - station["lon"]) <= tolerance


def fetch_batched(url, stations, make_query, budget, batch, log=print, give_up_after=2, **kw):
    """Run `make_query(batch_of_stations)` for each batch. Returns ({triplet: response}, {triplet: error}).

    Stops early on a daily or hourly limit, the run's call cap or deadline, or after `give_up_after` batches in a row
    failed (the endpoint is down; more tries would only add load)."""
    out, failed = {}, {}
    in_a_row = 0
    for i in range(0, len(stations), batch):
        chunk = stations[i:i + batch]
        try:
            res = get(url, make_query(chunk), budget, **kw)
            if len(res) != len(chunk):
                raise OpenMeteoError(f"expected {len(chunk)} locations, got {len(res)}")
            in_a_row = 0
            for s, r in zip(chunk, res):
                if not same_place(s, r):
                    failed[s["t"]] = "Open-Meteo answered for another location"
                elif r.get("error"):
                    out[s["t"]] = {"error": True, "reason": clean_text(r.get("reason", "unknown"))}
                else:
                    out[s["t"]] = r
        except OpenMeteoError as e:
            log(f"open-meteo: batch {i // batch + 1} failed: {e}")
            for s in chunk:
                failed[s["t"]] = str(e)
            in_a_row += 1
            if e.stop or in_a_row >= give_up_after:
                why = str(e) if e.stop else f"{e} (gave up after {in_a_row} failed batches in a row)"
                if not e.stop:
                    log(f"open-meteo: {in_a_row} batches in a row failed; skipping the rest of this endpoint")
                for s in stations[i + batch:]:
                    failed[s["t"]] = why
                break  # the rest would fail the same way
    return out, failed
