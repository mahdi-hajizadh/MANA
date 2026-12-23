use crate::types::DateTimeInfo;
use chrono::{Datelike, Local, Timelike, Weekday};

const JALALI_MONTHS: [&str; 13] = [
    "",
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
];

pub fn to_persian_digits(input: &str) -> String {
    input
        .chars()
        .map(|c| match c {
            '0' => '۰',
            '1' => '۱',
            '2' => '۲',
            '3' => '۳',
            '4' => '۴',
            '5' => '۵',
            '6' => '۶',
            '7' => '۷',
            '8' => '۸',
            '9' => '۹',
            other => other,
        })
        .collect()
}

/// Standard accurate Gregorian -> Jalali (Solar Hijri) conversion.
pub fn gregorian_to_jalali(gy: i32, gm: u32, gd: u32) -> (i32, u32, u32) {
    let g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];
    let gy2 = if gm > 2 { gy + 1 } else { gy };
    let mut days = 355_666
        + (365 * gy)
        + ((gy2 + 3) / 4)
        - ((gy2 + 99) / 100)
        + ((gy2 + 399) / 400)
        + (gd as i32)
        + g_d_m[(gm.saturating_sub(1) as usize).min(11)];
    let mut jy = -1595 + 33 * (days / 12053);
    days %= 12053;
    jy += 4 * (days / 1461);
    days %= 1461;
    if days > 365 {
        jy += (days - 1) / 365;
        days = (days - 1) % 365;
    }
    let (jm, jd) = if days < 186 {
        (1 + (days / 31) as u32, 1 + (days % 31) as u32)
    } else {
        (
            7 + ((days - 186) / 30) as u32,
            1 + ((days - 186) % 30) as u32,
        )
    };
    (jy, jm, jd)
}

fn persian_weekday(wd: Weekday) -> &'static str {
    match wd {
        Weekday::Mon => "دوشنبه",
        Weekday::Tue => "سه‌شنبه",
        Weekday::Wed => "چهارشنبه",
        Weekday::Thu => "پنجشنبه",
        Weekday::Fri => "جمعه",
        Weekday::Sat => "شنبه",
        Weekday::Sun => "یکشنبه",
    }
}

pub fn current_datetime_info() -> DateTimeInfo {
    let now = Local::now();
    let (jy, jm, jd) = gregorian_to_jalali(now.year(), now.month(), now.day());
    let wd = persian_weekday(now.weekday());
    let month_name = JALALI_MONTHS.get(jm as usize).copied().unwrap_or("");
    let date_part = format!(
        "{} {} {}",
        to_persian_digits(&jd.to_string()),
        month_name,
        to_persian_digits(&jy.to_string())
    );
    let time_part = format!(
        "{} و {} دقیقه",
        to_persian_digits(&now.hour().to_string()),
        to_persian_digits(&now.minute().to_string())
    );
    DateTimeInfo {
        iso_local: now.to_rfc3339(),
        jalali_year: jy,
        jalali_month: jm,
        jalali_day: jd,
        speakable_time_fa: format!("ساعت {time_part} است."),
        speakable_date_fa: format!("امروز {wd}، {date_part} است."),
        speakable_now_fa: format!("الان {wd}، {date_part}، ساعت {time_part} است."),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn known_jalali_dates() {
        assert_eq!(gregorian_to_jalali(2026, 3, 21), (1405, 1, 1));
        assert_eq!(gregorian_to_jalali(2025, 3, 20), (1403, 12, 30));
        assert_eq!(gregorian_to_jalali(2026, 12, 23), (1405, 10, 2));
    }
}
