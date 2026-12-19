"""Pure functions that turn raw daily series into the numbers the app shows. Unit-tested."""
import math
import re
from datetime import date, timedelta

TRIPLET = re.compile(r"[0-9]{1,10}:[A-Z]{2}:SNTL")  # ASCII digits only, and short: it becomes a file name
# Generous box around the western states SNOTEL covers here (WA..NM, CA..SD). A station outside it is bad metadata.
LAT_RANGE = (30.0, 50.0)
LON_RANGE = (-126.0, -95.0)


def valid_triplet(t) -> bool:
    """Triplets end up in file names, so only `<number>:<STATE>:SNTL` is accepted (1 to 10 ASCII digits, as the
    engine's check)."""
    return isinstance(t, str) and TRIPLET.fullmatch(t) is not None


def in_west(lat, lon) -> bool:
    ok = all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (lat, lon))
    return ok and LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]


def std_offset_hours(state, lat, lon):
    """Standard-time UTC offset. SNOTEL reports in local standard time all year, so no daylight saving."""
    if state == "ID":
        return -8 if lat >= 45.5 else -7  # north of the Salmon River keeps Pacific time (approximate line)
    if state == "OR" and lon > -117.6 and lat < 44.6:
        return -7  # Malheur County is on Mountain time
    return -8 if state in ("WA", "OR", "CA", "NV") else -7


def water_year(d: date) -> int:
    """Water year runs Oct 1 - Sep 30 and is named for the year it ends in."""
    return d.year + 1 if d.month >= 10 else d.year


def wy_start(wy: int) -> date:
    return date(wy - 1, 10, 1)


def last_valid(series):
    """series: list of (date_str, value). Returns (date_str, value) of the latest non-null value."""
    for dt, v in reversed(series):
        if v is not None:
            return dt, v
    return None, None


def change_over(series, days):
    """Change between the latest valid value and the valid value `days` calendar days earlier.

    Uses calendar days (not reading count) so a gap in reporting doesn't stretch the window.
    """
    dt, v = last_valid(series)
    if dt is None:
        return None
    target = (date.fromisoformat(dt) - timedelta(days=days)).isoformat()
    past = dict(series).get(target)
    return None if past is None else round(v - past, 1)


def pct_of_median(value, median):
    if value is None or median is None or median <= 0:
        return None
    pct = 100 * value / median
    return round(pct) if math.isfinite(pct) else None  # a subnormal median overflows to infinity


def is_stale(asof: str, today: date, max_age_days=2) -> bool:
    return asof is None or (today - date.fromisoformat(asof)).days > max_age_days


def align_to_wy(values: dict, wy: int, days: int):
    """values: {date_str: x}. Returns a list indexed by day-of-water-year (0 = Oct 1)."""
    start = wy_start(wy)
    return [values.get((start + timedelta(days=i)).isoformat()) for i in range(days)]
