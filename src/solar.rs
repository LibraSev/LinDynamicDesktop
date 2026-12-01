use crate::config::{Config, ScheduleMode};
use anyhow::{Context, Result, bail};
use chrono::{DateTime, Duration, Local, NaiveDate, NaiveTime, TimeZone, Utc};
use serde::Serialize;

const DAY_SECONDS: f64 = 86_400.0;
const J1970: f64 = 2_440_588.0;
const J2000: f64 = 2_451_545.0;
const J0: f64 = 0.0009;
const RAD: f64 = std::f64::consts::PI / 180.0;
const OBLIQUITY: f64 = 23.4397 * RAD;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum PolarState {
    Normal,
    PolarDay,
    PolarNight,
}

#[derive(Debug, Clone, Serialize)]
pub struct SolarData {
    pub date: NaiveDate,
    pub polar_state: PolarState,
    pub solar_noon: DateTime<Local>,
    pub dawn: Option<DateTime<Local>>,
    pub sunrise: Option<DateTime<Local>>,
    pub golden_hour_end: Option<DateTime<Local>>,
    pub golden_hour: Option<DateTime<Local>>,
    pub sunset: Option<DateTime<Local>>,
    pub dusk: Option<DateTime<Local>>,
}

impl SolarData {
    pub fn has_full_twilight(&self) -> bool {
        self.polar_state == PolarState::Normal
            && self.dawn.is_some()
            && self.golden_hour_end.is_some()
            && self.golden_hour.is_some()
            && self.dusk.is_some()
            && self.dawn < self.golden_hour_end
            && self.golden_hour_end < self.golden_hour
            && self.golden_hour < self.dusk
    }

    pub fn has_sunrise_sunset(&self) -> bool {
        self.polar_state == PolarState::Normal
            && self.sunrise.is_some()
            && self.sunset.is_some()
            && self.sunrise < self.sunset
    }
}

pub fn solar_data_for_config(date: NaiveDate, cfg: &Config) -> Result<SolarData> {
    match cfg.mode {
        ScheduleMode::Solar => calculate_solar(date, cfg.location.latitude, cfg.location.longitude),
        ScheduleMode::Schedule => {
            let sr = cfg.schedule.parse_sunrise()?;
            let ss = cfg.schedule.parse_sunset()?;
            Ok(from_custom_schedule(
                date,
                sr,
                ss,
                cfg.schedule.transition_minutes,
            ))
        }
    }
}

/// Port of SunCalc / NOAA astronomical equations matching WinDynamicDesktop's SunriseSunsetService.
/// Angles:
/// - Civil twilight (dawn / dusk): -6.0 deg
/// - Sunrise / Sunset (upper limb + refraction): -0.833 deg
/// - Golden hour boundary: +6.0 deg
pub fn calculate_solar(date: NaiveDate, lat_deg: f64, lon_deg: f64) -> Result<SolarData> {
    // SunCalc convention: lw = -longitude in radians (west is positive)
    let lw = -lon_deg * RAD;
    let phi = lat_deg * RAD;

    // Reference midday in local timezone converted to UTC Julian Date
    let local_midday = local_datetime(date, NaiveTime::from_hms_opt(12, 0, 0).unwrap());
    let d = to_days(local_midday.with_timezone(&Utc));
    let n = (d - J0 - lw / (2.0 * std::f64::consts::PI)).round();

    let ds = approx_transit(0.0, lw, n);
    let m = solar_mean_anomaly(ds);
    let l = ecliptic_longitude(m);
    let dec = declination(l, 0.0);
    let j_noon = solar_transit_j(ds, m, l);
    let solar_noon = from_julian(j_noon)?;

    // Sun altitude at solar noon to distinguish PolarDay vs PolarNight
    let max_alt_sin = phi.sin() * dec.sin() + phi.cos() * dec.cos();
    let max_alt_deg = max_alt_sin.clamp(-1.0, 1.0).asin() / RAD;

    let geometry = SunGeometry {
        lw,
        phi,
        dec,
        n,
        m,
        l,
        j_noon,
    };

    let (sunrise, sunset) = sun_angle_pair(-0.833, &geometry)?;
    let (dawn, dusk) = sun_angle_pair(-6.0, &geometry)?;
    let (golden_hour_end, golden_hour) = sun_angle_pair(6.0, &geometry)?;

    let polar_state = match (&sunrise, &sunset) {
        (Some(_), Some(_)) => PolarState::Normal,
        _ => {
            if max_alt_deg >= -0.833 {
                PolarState::PolarDay
            } else {
                PolarState::PolarNight
            }
        }
    };

    Ok(SolarData {
        date,
        polar_state,
        solar_noon,
        dawn,
        sunrise,
        golden_hour_end,
        golden_hour,
        sunset,
        dusk,
    })
}

pub fn from_custom_schedule(
    date: NaiveDate,
    sunrise_time: NaiveTime,
    sunset_time: NaiveTime,
    transition_minutes: u32,
) -> SolarData {
    let sunrise = local_datetime(date, sunrise_time);
    let mut sunset = local_datetime(date, sunset_time);
    if sunset <= sunrise {
        sunset = sunrise + Duration::hours(12);
    }

    let day_len = sunset - sunrise;
    let max_half = (day_len / 4).max(Duration::minutes(1));
    let half = Duration::minutes((transition_minutes / 2) as i64).min(max_half);

    let dawn = sunrise - half;
    let golden_hour_end = sunrise + half;
    let golden_hour = sunset - half;
    let dusk = sunset + half;
    let solar_noon = sunrise + day_len / 2;

    SolarData {
        date,
        polar_state: PolarState::Normal,
        solar_noon,
        dawn: Some(dawn),
        sunrise: Some(sunrise),
        golden_hour_end: Some(golden_hour_end),
        golden_hour: Some(golden_hour),
        sunset: Some(sunset),
        dusk: Some(dusk),
    }
}

/// 太阳几何中间量。打包成结构体，避免逐个 f64 传参（原实现有 8 个参数）。
struct SunGeometry {
    lw: f64,
    phi: f64,
    dec: f64,
    n: f64,
    m: f64,
    l: f64,
    j_noon: f64,
}

/// 某个太阳高度角对应的 (升起, 落下) 时刻，极昼/极夜时为 (None, None)。
type SunTimes = (Option<DateTime<Local>>, Option<DateTime<Local>>);

fn sun_angle_pair(angle_deg: f64, g: &SunGeometry) -> Result<SunTimes> {
    let cos_w = ((angle_deg * RAD).sin() - g.phi.sin() * g.dec.sin()) / (g.phi.cos() * g.dec.cos());
    if !(-1.0..=1.0).contains(&cos_w) {
        return Ok((None, None));
    }
    let w = cos_w.acos();
    let a = approx_transit(w, g.lw, g.n);
    let j_set = solar_transit_j(a, g.m, g.l);
    let j_rise = g.j_noon - (j_set - g.j_noon);
    Ok((Some(from_julian(j_rise)?), Some(from_julian(j_set)?)))
}

fn to_julian(dt: DateTime<Utc>) -> f64 {
    let secs = dt.timestamp() as f64 + (dt.timestamp_subsec_nanos() as f64 / 1e9);
    secs / DAY_SECONDS - 0.5 + J1970
}

fn from_julian(j: f64) -> Result<DateTime<Local>> {
    // 以前这里用 unwrap_or_else(Utc::now) 静默兜底，天文计算异常时会悄悄返回"现在"，
    // 表现为壁纸时间表莫名其妙偏移且毫无线索。
    if !j.is_finite() {
        bail!("solar calculation produced a non-finite Julian date ({j})");
    }
    let secs_f64 = (j + 0.5 - J1970) * DAY_SECONDS;
    let secs = secs_f64.floor() as i64;
    let nanos = ((secs_f64 - secs as f64) * 1e9).clamp(0.0, 999_999_999.0) as u32;
    let utc = Utc
        .timestamp_opt(secs, nanos)
        .single()
        .with_context(|| format!("Julian date {j} maps to an out-of-range timestamp"))?;
    Ok(utc.with_timezone(&Local))
}

fn to_days(dt: DateTime<Utc>) -> f64 {
    to_julian(dt) - J2000
}

fn approx_transit(ht: f64, lw: f64, n: f64) -> f64 {
    J0 + (ht + lw) / (2.0 * std::f64::consts::PI) + n
}

fn solar_mean_anomaly(d: f64) -> f64 {
    RAD * (357.5291 + 0.98560028 * d)
}

fn ecliptic_longitude(m: f64) -> f64 {
    let c = RAD * (1.9148 * m.sin() + 0.02 * (2.0 * m).sin() + 0.0003 * (3.0 * m).sin());
    let p = RAD * 102.9372; // perihelion of the Earth
    m + c + p + std::f64::consts::PI
}

fn declination(l: f64, b: f64) -> f64 {
    (b.sin() * OBLIQUITY.cos() + b.cos() * OBLIQUITY.sin() * l.sin()).asin()
}

fn solar_transit_j(ds: f64, m: f64, l: f64) -> f64 {
    J2000 + ds + 0.0053 * m.sin() - 0.0069 * (2.0 * l).sin()
}

pub fn local_datetime(date: NaiveDate, time: NaiveTime) -> DateTime<Local> {
    let naive = date.and_time(time);
    Local
        .from_local_datetime(&naive)
        .earliest()
        .or_else(|| Local.from_local_datetime(&naive).latest())
        .unwrap_or_else(|| Utc.from_utc_datetime(&naive).with_timezone(&Local))
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::FixedOffset;

    #[test]
    fn beijing_equinox_and_solstice_reasonable() {
        let tz = FixedOffset::east_opt(8 * 3600).unwrap();
        // Beijing: 39.9042 N, 116.4074 E on 2026-03-21 (near spring equinox)
        let eq = calculate_solar(
            NaiveDate::from_ymd_opt(2026, 3, 21).unwrap(),
            39.9042,
            116.4074,
        )
        .unwrap();
        assert_eq!(eq.polar_state, PolarState::Normal);
        assert!(eq.has_full_twilight());
        let sr = eq.sunrise.unwrap().with_timezone(&tz);
        let ss = eq.sunset.unwrap().with_timezone(&tz);
        // Expected around 06:16 and 18:27 CST
        assert!(
            (sr.hour() == 6) && (sr.minute() <= 35),
            "unexpected sunrise {sr}"
        );
        assert!(
            (ss.hour() == 18) && (ss.minute() >= 10 && ss.minute() <= 45),
            "unexpected sunset {ss}"
        );

        // Summer solstice: 2026-06-21
        let sum = calculate_solar(
            NaiveDate::from_ymd_opt(2026, 6, 21).unwrap(),
            39.9042,
            116.4074,
        )
        .unwrap();
        let sr_s = sum.sunrise.unwrap().with_timezone(&tz);
        let ss_s = sum.sunset.unwrap().with_timezone(&tz);
        assert!(sr_s.hour() == 4, "unexpected summer sunrise {sr_s}");
        assert!(ss_s.hour() == 19, "unexpected summer sunset {ss_s}");
    }

    #[test]
    fn polar_day_and_night_handled_without_nan() {
        // Tromso / Svalbard (78.22 N, 15.63 E)
        let june =
            calculate_solar(NaiveDate::from_ymd_opt(2026, 6, 21).unwrap(), 78.22, 15.63).unwrap();
        assert_eq!(june.polar_state, PolarState::PolarDay);

        let dec =
            calculate_solar(NaiveDate::from_ymd_opt(2026, 12, 21).unwrap(), 78.22, 15.63).unwrap();
        assert_eq!(dec.polar_state, PolarState::PolarNight);
    }

    #[test]
    fn custom_schedule_builds_ordered_segments() {
        let d = NaiveDate::from_ymd_opt(2026, 11, 30).unwrap();
        let data = from_custom_schedule(
            d,
            NaiveTime::from_hms_opt(6, 30, 0).unwrap(),
            NaiveTime::from_hms_opt(18, 30, 0).unwrap(),
            60,
        );
        assert!(data.has_full_twilight());
        assert_eq!(
            data.dawn.unwrap().time(),
            NaiveTime::from_hms_opt(6, 0, 0).unwrap()
        );
        assert_eq!(
            data.golden_hour_end.unwrap().time(),
            NaiveTime::from_hms_opt(7, 0, 0).unwrap()
        );
        assert_eq!(
            data.golden_hour.unwrap().time(),
            NaiveTime::from_hms_opt(18, 0, 0).unwrap()
        );
        assert_eq!(
            data.dusk.unwrap().time(),
            NaiveTime::from_hms_opt(19, 0, 0).unwrap()
        );
    }

    use chrono::Timelike;
}
