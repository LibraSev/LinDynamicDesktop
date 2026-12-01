use crate::config::Config;
use crate::solar::{self, PolarState, SolarData};
use crate::theme::LoadedTheme;
use anyhow::Result;
use chrono::{DateTime, Duration, Local, NaiveDate};
use serde::Serialize;
use std::path::PathBuf;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum DaySegment {
    Sunrise,
    Day,
    Sunset,
    Night,
}

impl DaySegment {
    /// 词表 key；CLI/GUI 都从这里取显示名。
    pub fn label_key(self) -> &'static str {
        match self {
            DaySegment::Sunrise => "common.segment.sunrise",
            DaySegment::Day => "common.segment.day",
            DaySegment::Sunset => "common.segment.sunset",
            DaySegment::Night => "common.segment.night",
        }
    }

    /// 固定英文：daemon 日志需要稳定可 grep，不随界面语言变化。
    pub fn label_en(self) -> &'static str {
        crate::i18n::t_en(self.label_key())
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct ScheduleDecision {
    pub segment: DaySegment,
    pub image_id: i32,
    pub image_filename: String,
    pub image_path: PathBuf,
    pub slice_index: usize,
    pub slice_count: usize,
    pub slice_start: DateTime<Local>,
    pub next_update: DateTime<Local>,
}

#[derive(Debug, Clone, Serialize)]
pub struct TimelineEntry {
    pub segment: DaySegment,
    pub image_id: i32,
    pub image_filename: String,
    pub image_path: PathBuf,
    pub start: DateTime<Local>,
    pub end: DateTime<Local>,
    pub is_current: bool,
}

struct SegmentWindow<'a> {
    segment: DaySegment,
    start: DateTime<Local>,
    end: DateTime<Local>,
    images: &'a [i32],
}

pub fn evaluate(
    theme: &LoadedTheme,
    cfg: &Config,
    now: DateTime<Local>,
) -> Result<ScheduleDecision> {
    let today = now.date_naive();
    let yesterday = today - Duration::days(1);
    let tomorrow = today + Duration::days(1);

    let s_prev = solar::solar_data_for_config(yesterday, cfg)?;
    let s_curr = solar::solar_data_for_config(today, cfg)?;
    let s_next = solar::solar_data_for_config(tomorrow, cfg)?;

    let window = select_active_window(theme, &s_prev, &s_curr, &s_next, now);
    Ok(resolve_slice(theme, &window, now))
}

pub fn daily_timeline(
    theme: &LoadedTheme,
    cfg: &Config,
    date: NaiveDate,
    now: DateTime<Local>,
) -> Result<Vec<TimelineEntry>> {
    let s_prev = solar::solar_data_for_config(date - Duration::days(1), cfg)?;
    let s_curr = solar::solar_data_for_config(date, cfg)?;
    let s_next = solar::solar_data_for_config(date + Duration::days(1), cfg)?;

    let windows = build_day_windows(theme, &s_prev, &s_curr, &s_next);
    let mut entries = Vec::new();

    for w in windows {
        let count = w.images.len();
        if count == 0 || w.end <= w.start {
            continue;
        }
        let total_ms = (w.end - w.start).num_milliseconds();
        for (idx, &img_id) in w.images.iter().enumerate() {
            let start = w.start + Duration::milliseconds((total_ms * idx as i64) / count as i64);
            let end = if idx + 1 == count {
                w.end
            } else {
                w.start + Duration::milliseconds((total_ms * (idx + 1) as i64) / count as i64)
            };
            entries.push(TimelineEntry {
                segment: w.segment,
                image_id: img_id,
                image_filename: theme.config.image_name_for_id(img_id),
                image_path: theme.image_path(img_id),
                start,
                end,
                is_current: now >= start && now < end,
            });
        }
    }

    Ok(entries)
}

fn build_day_windows<'a>(
    theme: &'a LoadedTheme,
    s_prev: &SolarData,
    s_curr: &SolarData,
    s_next: &SolarData,
) -> Vec<SegmentWindow<'a>> {
    let day_list = &theme.config.day_image_list;
    let night_list = &theme.config.night_image_list;

    match s_curr.polar_state {
        PolarState::PolarDay => {
            let start = s_curr.solar_noon - Duration::hours(12);
            let end = s_curr.solar_noon + Duration::hours(12);
            return vec![SegmentWindow {
                segment: DaySegment::Day,
                start,
                end,
                images: day_list,
            }];
        }
        PolarState::PolarNight => {
            let start = s_curr.solar_noon - Duration::hours(12);
            let end = s_curr.solar_noon + Duration::hours(12);
            return vec![SegmentWindow {
                segment: DaySegment::Night,
                start,
                end,
                images: night_list,
            }];
        }
        PolarState::Normal => {}
    }

    let use_four = theme.config.has_four_segments() && s_curr.has_full_twilight();
    if use_four {
        let sr_list = theme.config.sunrise_image_list.as_deref().unwrap();
        let ss_list = theme.config.sunset_image_list.as_deref().unwrap();

        let dawn = s_curr.dawn.unwrap();
        let gh_end = s_curr.golden_hour_end.unwrap();
        let gh_start = s_curr.golden_hour.unwrap();
        let dusk = s_curr.dusk.unwrap();

        let prev_dusk = s_prev
            .dusk
            .or(s_prev.sunset)
            .unwrap_or(dawn - Duration::hours(10));
        let next_dawn = s_next
            .dawn
            .or(s_next.sunrise)
            .unwrap_or(dusk + Duration::hours(10));

        vec![
            SegmentWindow {
                segment: DaySegment::Night,
                start: prev_dusk,
                end: dawn,
                images: night_list,
            },
            SegmentWindow {
                segment: DaySegment::Sunrise,
                start: dawn,
                end: gh_end,
                images: sr_list,
            },
            SegmentWindow {
                segment: DaySegment::Day,
                start: gh_end,
                end: gh_start,
                images: day_list,
            },
            SegmentWindow {
                segment: DaySegment::Sunset,
                start: gh_start,
                end: dusk,
                images: ss_list,
            },
            SegmentWindow {
                segment: DaySegment::Night,
                start: dusk,
                end: next_dawn,
                images: night_list,
            },
        ]
    } else if s_curr.has_sunrise_sunset() {
        let sr = s_curr.sunrise.unwrap();
        let ss = s_curr.sunset.unwrap();
        let prev_ss = s_prev.sunset.unwrap_or(sr - Duration::hours(12));
        let next_sr = s_next.sunrise.unwrap_or(ss + Duration::hours(12));

        vec![
            SegmentWindow {
                segment: DaySegment::Night,
                start: prev_ss,
                end: sr,
                images: night_list,
            },
            SegmentWindow {
                segment: DaySegment::Day,
                start: sr,
                end: ss,
                images: day_list,
            },
            SegmentWindow {
                segment: DaySegment::Night,
                start: ss,
                end: next_sr,
                images: night_list,
            },
        ]
    } else {
        let start = s_curr.solar_noon - Duration::hours(12);
        let end = s_curr.solar_noon + Duration::hours(12);
        vec![SegmentWindow {
            segment: DaySegment::Day,
            start,
            end,
            images: day_list,
        }]
    }
}

fn select_active_window<'a>(
    theme: &'a LoadedTheme,
    s_prev: &SolarData,
    s_curr: &SolarData,
    s_next: &SolarData,
    now: DateTime<Local>,
) -> SegmentWindow<'a> {
    let windows = build_day_windows(theme, s_prev, s_curr, s_next);
    for w in &windows {
        if now >= w.start && now < w.end {
            return SegmentWindow {
                segment: w.segment,
                start: w.start,
                end: w.end,
                images: w.images,
            };
        }
    }
    // Fallback if `now` falls slightly outside due to polar transition across days
    if let Some(first) = windows.first()
        && now < first.start
    {
        return SegmentWindow {
            segment: first.segment,
            start: now,
            end: first.start,
            images: first.images,
        };
    }
    let last = windows.last().unwrap();
    SegmentWindow {
        segment: last.segment,
        start: last.start,
        end: (now + Duration::minutes(15)).max(last.end),
        images: last.images,
    }
}

fn resolve_slice(
    theme: &LoadedTheme,
    window: &SegmentWindow<'_>,
    now: DateTime<Local>,
) -> ScheduleDecision {
    let count = window.images.len().max(1);
    let total_ms = (window.end - window.start).num_milliseconds().max(1);
    let elapsed_ms = (now - window.start)
        .num_milliseconds()
        .clamp(0, total_ms - 1);

    let idx = (((elapsed_ms as i128) * (count as i128)) / (total_ms as i128)) as usize;
    let idx = idx.min(count - 1);

    let slice_start = window.start + Duration::milliseconds((total_ms * idx as i64) / count as i64);
    let next_update = if idx + 1 == count {
        window.end
    } else {
        window.start + Duration::milliseconds((total_ms * (idx + 1) as i64) / count as i64)
    };

    let image_id = window.images[idx];
    ScheduleDecision {
        segment: window.segment,
        image_id,
        image_filename: theme.config.image_name_for_id(image_id),
        image_path: theme.image_path(image_id),
        slice_index: idx,
        slice_count: count,
        slice_start,
        next_update,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{Config, ScheduleMode};
    use crate::theme::ThemeConfig;
    use chrono::NaiveTime;

    fn mojave_mock_theme() -> LoadedTheme {
        LoadedTheme {
            name: "Mojave_Desert".to_string(),
            source_path: PathBuf::from("/tmp/Mojave_Desert.ddw"),
            image_dir: PathBuf::from("/tmp/mojave"),
            config: ThemeConfig {
                image_filename: "Mojave_Desert_*.jpg".to_string(),
                image_credits: Some("Apple".to_string()),
                display_name: None,
                day_highlight: None,
                night_highlight: None,
                sunrise_image_list: Some(vec![2, 3, 4]),
                day_image_list: vec![5, 6, 7, 8, 9, 10, 11],
                sunset_image_list: Some(vec![1, 12, 13]),
                night_image_list: vec![14, 15, 16],
            },
        }
    }

    #[test]
    fn four_segment_custom_schedule_walks_all_16_images() {
        let theme = mojave_mock_theme();
        let mut cfg = Config {
            mode: ScheduleMode::Schedule,
            ..Config::default()
        };
        cfg.schedule.sunrise = "06:30".to_string();
        cfg.schedule.sunset = "18:30".to_string();
        cfg.schedule.transition_minutes = 60;

        let d = NaiveDate::from_ymd_opt(2026, 11, 30).unwrap();

        // 06:05 -> Sunrise slice 0 (image 2)
        let t1 = solar::local_datetime(d, NaiveTime::from_hms_opt(6, 5, 0).unwrap());
        let d1 = evaluate(&theme, &cfg, t1).unwrap();
        assert_eq!(d1.segment, DaySegment::Sunrise);
        assert_eq!(d1.image_id, 2);
        assert!(d1.next_update > t1);

        // 12:30 -> Day middle (image 8)
        let t2 = solar::local_datetime(d, NaiveTime::from_hms_opt(12, 30, 0).unwrap());
        let d2 = evaluate(&theme, &cfg, t2).unwrap();
        assert_eq!(d2.segment, DaySegment::Day);
        assert_eq!(d2.image_id, 8);

        // 18:05 -> Sunset slice 0 (image 1)
        let t3 = solar::local_datetime(d, NaiveTime::from_hms_opt(18, 5, 0).unwrap());
        let d3 = evaluate(&theme, &cfg, t3).unwrap();
        assert_eq!(d3.segment, DaySegment::Sunset);
        assert_eq!(d3.image_id, 1);

        // 01:00 -> Night (across midnight, image 15)
        let t4 = solar::local_datetime(d, NaiveTime::from_hms_opt(1, 0, 0).unwrap());
        let d4 = evaluate(&theme, &cfg, t4).unwrap();
        assert_eq!(d4.segment, DaySegment::Night);
        assert_eq!(d4.image_id, 15);
    }

    #[test]
    fn two_segment_theme_falls_back_cleanly() {
        let mut theme = mojave_mock_theme();
        theme.config.sunrise_image_list = None;
        theme.config.sunset_image_list = None;
        let cfg = Config::default();

        let d = NaiveDate::from_ymd_opt(2026, 6, 21).unwrap();
        let noon = solar::local_datetime(d, NaiveTime::from_hms_opt(12, 0, 0).unwrap());
        let dec = evaluate(&theme, &cfg, noon).unwrap();
        assert_eq!(dec.segment, DaySegment::Day);

        let midnight = solar::local_datetime(d, NaiveTime::from_hms_opt(0, 30, 0).unwrap());
        let dec_n = evaluate(&theme, &cfg, midnight).unwrap();
        assert_eq!(dec_n.segment, DaySegment::Night);
    }

    #[test]
    fn timeline_advances_monotonically_through_next_update() {
        let theme = mojave_mock_theme();
        let cfg = Config::default();
        let d = NaiveDate::from_ymd_opt(2026, 11, 30).unwrap();
        let mut cursor = solar::local_datetime(d, NaiveTime::from_hms_opt(0, 1, 0).unwrap());
        let end = cursor + Duration::hours(24);
        let mut hops = 0;

        while cursor < end && hops < 40 {
            let dec = evaluate(&theme, &cfg, cursor).unwrap();
            assert!(
                dec.next_update > cursor,
                "next_update {} did not advance past {}",
                dec.next_update,
                cursor
            );
            cursor = dec.next_update + Duration::seconds(1);
            hops += 1;
        }
        assert!(
            (14..=20).contains(&hops),
            "expected ~16 transitions/day, got {hops}"
        );
    }
}
