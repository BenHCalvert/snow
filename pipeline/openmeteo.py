"""Thin Open-Meteo client: batched multi-location requests, a call budget, and retries (standard library only).

Open-Meteo's free tier allows about 600 calls a minute, 5,000 an hour, and 10,000 a day. A request counts as
more than one call when it asks for many variables or many days, so every request here is weighed first and
the client waits when a minute's budget would run over.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

FORECAST_API = "https://api.open-meteo.com/v1/forecast"
PREVIOUS_RUNS_API = "https://previous-runs-api.open-meteo.com/v1/forecast"
UA = {"User-Agent": "snow-within-reach/0.2 (+https://github.com/BenHCalvert/snow)"}

# Ask in GMT: the engine converts to each station's local *standard* time, which is what SNOTEL reports in.
COMMON = {"temperature_unit": "fahrenheit", "precipitation_unit": "inch", "timezone": "GMT"}


class OpenMeteoError(Exception):
    """A request that failed after retries, or one not worth retrying (the daily limit)."""


def call_weight(locations, variables, days):
    """How many API calls Open-Meteo counts for a request (more than 10 variables or 14 days costs extra)."""
    return locations * max(1.0, variables / 10) * max(1.0, days / 14)


class Budget:
    """Keeps the calls sent in any 60-second window under `per_minute`. Clock and sleep are injectable for tests."""

    def __init__(self, per_minute=400, clock=time.monotonic, sleep=time.sleep):
        self.per_minute = per_minute
        self.clock = clock
        self.sleep = sleep
        self.sent = []  # (time, weight)
        self.total = 0.0

    def wait_for(self, weight):
        while True:
            now = self.clock()
            self.sent = [(t, w) for t, w in self.sent if now - t < 60]
            used = sum(w for _, w in self.sent)
            if not self.sent or used + weight <= self.per_minute:
                self.sent.append((now, weight))
                self.total += weight
                return
            self.sleep(max(0.5, 60 - (now - self.sent[0][0])))


def location_params(stations):
    """Comma-separated coordinates. Elevation (meters) makes Open-Meteo downscale temperature to the station."""
    return {
        "latitude": ",".join(f"{s['lat']:.4f}" for s in stations),
        "longitude": ",".join(f"{s['lon']:.4f}" for s in stations),
        "elevation": ",".join(str(round(s["elev"] * 0.3048)) for s in stations),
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
        return json.loads(e.read().decode()).get("reason", "")
    except Exception:
        return ""


def get(url, query, budget, tries=4, backoff=5.0, timeout=120, opener=urllib.request.urlopen, sleep=time.sleep):
    """GET with retries and exponential backoff. Returns a list with one response per location, in order."""
    full = f"{url}?{urllib.parse.urlencode(query)}"
    weight = query_weight(query)
    last = None
    for i in range(tries):
        budget.wait_for(weight)
        try:
            with opener(urllib.request.Request(full, headers=UA), timeout=timeout) as r:
                body = json.load(r)
            return body if isinstance(body, list) else [body]
        except urllib.error.HTTPError as e:
            reason = _read_error(e)
            last = f"HTTP {e.code}: {reason or e.reason}"
            if "daily" in reason.lower() or e.code in (400, 404):
                raise OpenMeteoError(last) from e  # retrying won't help
            if e.code == 429:
                sleep(60)  # minutely or hourly limit: wait out the window
        except Exception as e:  # timeouts, resets, bad JSON
            last = f"{type(e).__name__}: {e}"
        if i < tries - 1:
            sleep(backoff * 3 ** i)
    raise OpenMeteoError(last or "request failed")


def fetch_batched(url, stations, make_query, budget, batch, log=print, **kw):
    """Run `make_query(batch_of_stations)` for each batch. Returns ({triplet: response}, {triplet: error})."""
    out, failed = {}, {}
    for i in range(0, len(stations), batch):
        chunk = stations[i:i + batch]
        try:
            res = get(url, make_query(chunk), budget, **kw)
            if len(res) != len(chunk):
                raise OpenMeteoError(f"expected {len(chunk)} locations, got {len(res)}")
            for s, r in zip(chunk, res):
                out[s["t"]] = r
        except OpenMeteoError as e:
            log(f"open-meteo: batch {i // batch + 1} failed: {e}")
            for s in chunk:
                failed[s["t"]] = str(e)
            if "daily" in str(e).lower():
                for s in stations[i + batch:]:
                    failed[s["t"]] = str(e)
                break  # the rest would fail the same way
    return out, failed

