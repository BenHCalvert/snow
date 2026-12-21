"""Thin client for the NRCS AWDB REST API and the OSRM routing table (standard library only)."""
import time
import urllib.error
import urllib.parse
import urllib.request

from guards import fetch_json, finite

API = "https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1"
OSRM = "https://router.project-osrm.org/table/v1/driving"
UA = {"User-Agent": "snow-within-reach/0.1"}

WESTERN_STATES = ["WA", "OR", "ID", "MT", "WY", "CA", "NV", "UT", "CO", "AZ", "NM", "SD"]


RETRY_4XX = {403, 408, 429}  # temporary refusals: NRCS has answered GitHub runners with a passing 403


def get_json(url, timeout=120, tries=4, seconds=None):
    """GET and parse JSON, retrying. Each try must finish within `timeout` seconds of wall-clock time as a whole (not
    just per socket read); `seconds`, if given, bounds all tries together. A 4xx answer is not retried (asking again
    won't change it), except 403, 408 and 429: NRCS sometimes refuses a GitHub runner for a moment. Non-finite numbers in the body read as None."""
    end = None if seconds is None else time.monotonic() + seconds
    for i in range(tries):
        left = timeout if end is None else min(timeout, end - time.monotonic())
        try:
            if left <= 0:
                raise TimeoutError(f"no answer within {seconds:.0f} s")
            return fetch_json(urllib.request.urlopen, urllib.request.Request(url, headers=UA), left)
        except Exception as e:
            pause = 3 * (i + 1)
            client_error = isinstance(e, urllib.error.HTTPError) and 400 <= e.code < 500 and e.code not in RETRY_4XX
            if client_error or i == tries - 1 or (end is not None and time.monotonic() + pause >= end):
                raise
            time.sleep(pause)


def stations(state, network="SNTL"):
    q = urllib.parse.urlencode({
        "stationTriplets": f"*:{state}:{network}", "activeOnly": "true",
        "returnForecastPointMetadata": "false", "returnReservoirMetadata": "false",
        "returnStationElements": "false"})
    return get_json(f"{API}/stations?{q}")


def daily(triplets, elements, start, end, median=False, **kw):
    """Return {triplet: {element: {date: (value, median)}}} for one batch of stations. `kw` goes to get_json."""
    params = {"stationTriplets": ",".join(triplets), "elements": ",".join(elements),
              "duration": "DAILY", "beginDate": start, "endDate": end}
    if median:
        params["centralTendencyType"] = "MEDIAN"
    out = {}
    for st in get_json(f"{API}/data?{urllib.parse.urlencode(params)}", **kw):
        d = out.setdefault(st["stationTriplet"], {})
        for e in st.get("data", []):
            d[e["stationElement"]["elementCode"]] = {
                v["date"][:10]: (v.get("value"), v.get("median")) for v in e.get("values", [])}
    return out


def drive_hours(origin, dests):
    """origin: (lat, lon); dests: list of (lat, lon). Returns hours (or None) per destination."""
    out = []
    for i in range(0, len(dests), 90):
        chunk = dests[i:i + 90]
        coords = ";".join([f"{origin[1]:.5f},{origin[0]:.5f}"] + [f"{lon:.5f},{lat:.5f}" for lat, lon in chunk])
        d = get_json(f"{OSRM}/{coords}?sources=0&annotations=duration")
        row = d["durations"][0][1:]
        if len(row) != len(chunk) or any(s is not None and not (finite(s) and s >= 0) for s in row):
            raise ValueError(f"OSRM returned an unusable duration row: {str(row)[:200]}")  # abort before writing
        out += [None if s is None else s / 3600 for s in row]
        time.sleep(1.5)  # the public demo server is shared; be polite
    return out
