//! Calendar math without a date crate: day numbers, epoch seconds, and ISO strings.
//!
//! All model data is requested in GMT. Each station has a fixed standard-time offset (SNOTEL reports in local
//! standard time all year), so a "local day" is just `(epoch + offset) / 86400`. No DST, no time zone database.

pub const HOUR: i64 = 3600;
pub const DAY: i64 = 86_400;

/// Days since 1970-01-01 for a proleptic Gregorian date (Howard Hinnant's `days_from_civil`).
pub fn days_from_civil(y: i64, m: u32, d: u32) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let m = m as i64;
    let doy = (153 * (if m > 2 { m - 3 } else { m + 9 }) + 2) / 5 + d as i64 - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

/// Inverse of [`days_from_civil`].
pub fn civil_from_days(z: i64) -> (i64, u32, u32) {
    let z = z + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if m <= 2 { yoe + era * 400 + 1 } else { yoe + era * 400 }, m, d)
}

/// "2026-12-18" -> day number.
pub fn parse_date(s: &str) -> Option<i64> {
    let b = s.as_bytes();
    if b.len() < 10 || b[4] != b'-' || b[7] != b'-' {
        return None;
    }
    let y = s.get(0..4)?.parse().ok()?;
    let m: u32 = s.get(5..7)?.parse().ok()?;
    let d: u32 = s.get(8..10)?.parse().ok()?;
    if !(1..=12).contains(&m) || !(1..=31).contains(&d) {
        return None;
    }
    Some(days_from_civil(y, m, d))
}

/// "2026-12-18T05:00" (or with ":00Z" / seconds) read as UTC -> epoch seconds.
pub fn parse_utc(s: &str) -> Option<i64> {
    let day = parse_date(s)?;
    let mut secs = 0;
    if s.len() >= 16 && matches!(s.as_bytes()[10], b'T' | b' ') {
        let h: i64 = s.get(11..13)?.parse().ok()?;
        let mi: i64 = s.get(14..16)?.parse().ok()?;
        secs = h * HOUR + mi * 60;
    }
    Some(day * DAY + secs)
}

/// Day number -> "2026-12-18".
pub fn date_string(day: i64) -> String {
    let (y, m, d) = civil_from_days(day);
    format!("{y:04}-{m:02}-{d:02}")
}

/// Epoch seconds -> "2026-12-18T05:00Z".
pub fn utc_string(epoch: i64) -> String {
    let day = epoch.div_euclid(DAY);
    let rem = epoch.rem_euclid(DAY);
    format!("{}T{:02}:{:02}Z", date_string(day), rem / HOUR, (rem % HOUR) / 60)
}

/// Local (standard time) day number of an instant.
pub fn local_day(epoch: i64, offset_s: i64) -> i64 {
    (epoch + offset_s).div_euclid(DAY)
}

/// Local day of an hourly *accumulation* that ends at `end` (it covers the hour before), so the value
/// stamped at local midnight belongs to the day that just ended. SNOTEL's daily precipitation uses the same
/// midnight-to-midnight convention.
pub fn interval_day(end: i64, offset_s: i64) -> i64 {
    local_day(end - HOUR, offset_s)
}

/// Day of week, 0 = Sunday.
pub fn weekday(day: i64) -> u32 {
    (day + 4).rem_euclid(7) as u32
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn civil_round_trip() {
        for day in [-1, 0, 1, 10_957, 20_805, 20_806, 73_048] {
            let (y, m, d) = civil_from_days(day);
            assert_eq!(days_from_civil(y, m, d), day);
        }
        assert_eq!(days_from_civil(1970, 1, 1), 0);
        assert_eq!(date_string(days_from_civil(2024, 2, 29)), "2024-02-29");
    }

    #[test]
    fn parses_open_meteo_and_nrcs_stamps() {
        assert_eq!(parse_utc("2026-12-18T05:00"), Some(parse_date("2026-12-18").unwrap() * DAY + 5 * HOUR));
        assert_eq!(parse_utc("2026-12-18"), Some(parse_date("2026-12-18").unwrap() * DAY));
        assert_eq!(utc_string(parse_utc("2026-12-18T05:00").unwrap()), "2026-12-18T05:00Z");
        assert_eq!(parse_date("2026-13-01"), None);
        assert_eq!(parse_date("nope"), None);
    }

    #[test]
    fn local_days_use_standard_time() {
        let mst = -7 * HOUR;
        let t = parse_utc("2026-12-18T06:00").unwrap(); // 11 PM MST on the 17th
        assert_eq!(date_string(local_day(t, mst)), "2026-12-17");
        // The accumulation stamped at local midnight (07:00 UTC) belongs to the day that just ended.
        let midnight = parse_utc("2026-12-18T07:00").unwrap();
        assert_eq!(date_string(interval_day(midnight, mst)), "2026-12-17");
        assert_eq!(date_string(interval_day(midnight + HOUR, mst)), "2026-12-18");
    }

    #[test]
    fn weekday_of_known_dates() {
        assert_eq!(weekday(parse_date("2026-12-18").unwrap()), 5); // Friday
        assert_eq!(weekday(0), 4); // 1970-01-01 was a Thursday
    }
}
