"""Modular Weather Service using WeatherAPI.com with 30-minute caching and Arabic NLU."""
import os
import re
import time

import httpx

from core.db import record_local_brain_hit
from features.islamic_hub import COUNTRY_PRESETS, get_user_country_code

_WEATHER_CACHE: dict[str, tuple[float, dict]] = {}
_CACHE_TTL_SEC = 1800

ARABIC_CITIES: dict[str, str] = {
    "القاهره": "Cairo",
    "مصر": "Cairo",
    "الاسكندريه": "Alexandria",
    "اسكندريه": "Alexandria",
    "الجيزه": "Giza",
    "المنصوره": "Mansoura",
    "طنطا": "Tanta",
    "اسوان": "Aswan",
    "الاقصر": "Luxor",
    "شرم الشيخ": "Sharm El Sheikh",
    "الغردقه": "Hurghada",
    "بورسعيد": "Port Said",
    "السويس": "Suez",
    "الرياض": "Riyadh",
    "السعوديه": "Riyadh",
    "جده": "Jeddah",
    "مكه": "Mecca",
    "المدينه": "Medina",
    "الدمام": "Dammam",
    "دبي": "Dubai",
    "الامارات": "Dubai",
    "ابوظبي": "Abu Dhabi",
    "الكويت": "Kuwait City",
    "عمان": "Amman",
    "الاردن": "Amman",
    "الدوحه": "Doha",
    "قطر": "Doha",
    "المغرب": "Casablanca",
    "تونس": "Tunis",
    "الجزائر": "Algiers",
    "لندن": "London",
}


async def _fetch_weather_data(city_query: str) -> dict | None:
    api_key = os.getenv("WEATHER_API_KEY", "").strip()
    if not api_key:
        return None
    key = city_query.strip().lower()
    cached = _WEATHER_CACHE.get(key)
    if cached and (time.time() - cached[0]) < _CACHE_TTL_SEC:
        return cached[1]
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(
                "https://api.weatherapi.com/v1/forecast.json",
                params={"key": api_key, "q": city_query, "days": 1, "aqi": "no", "alerts": "no", "lang": "ar"},
            )
            resp.raise_for_status()
            data = resp.json()
        _WEATHER_CACHE[key] = (time.time(), data)
        return data
    except Exception:
        return None


async def get_weather_report(user_id: int, city_query: str = "") -> str:
    if not city_query:
        code = await get_user_country_code(user_id)
        city_query = COUNTRY_PRESETS[code][0]
    data = await _fetch_weather_data(city_query)
    if not data or "current" not in data:
        return "تعذر جلب حالة الطقس حالياً، جرب مرة تانية بعد لحظة."

    loc = data.get("location", {})
    cur = data["current"]
    day = (data.get("forecast", {}).get("forecastday") or [{}])[0].get("day", {})
    cond = cur.get("condition", {}).get("text", "")
    temp = round(float(cur.get("temp_c", 0)))
    feels = round(float(cur.get("feelslike_c", temp)))
    hi = round(float(day.get("maxtemp_c", temp)))
    lo = round(float(day.get("mintemp_c", temp)))
    rain = int(day.get("daily_chance_of_rain", 0) or 0)
    hum = int(cur.get("humidity", 0) or 0)

    rain_line = f"\n🌧️ احتمال مطر: {rain}%" if rain > 0 else ""
    return (
        f"🌤️ حالة الطقس الآن — {loc.get('name', city_query)}:\n\n"
        f"🌡️ الحرارة: {temp}°C (الإحساس: {feels}°C)\n"
        f"☁️ الحالة: {cond}\n"
        f"📈 العظمى: {hi}°C | 📉 الصغرى: {lo}°C\n"
        f"💧 الرطوبة: {hum}%{rain_line}"
    )


async def get_briefing_weather_line(user_id: int) -> str:
    code = await get_user_country_code(user_id)
    city = COUNTRY_PRESETS[code][0]
    data = await _fetch_weather_data(city)
    if not data or "current" not in data:
        return ""
    cur = data["current"]
    day = (data.get("forecast", {}).get("forecastday") or [{}])[0].get("day", {})
    temp = round(float(cur.get("temp_c", 0)))
    cond = cur.get("condition", {}).get("text", "")
    rain = int(day.get("daily_chance_of_rain", 0) or 0)
    rain_txt = f" | 🌧️ مطر {rain}%" if rain >= 20 else ""
    return f"🌤️ الطقس ({city}): {temp}°C — {cond}{rain_txt}"


async def try_local_weather_command(user_id: int, norm: str, today_str: str) -> str | None:
    triggers = (
        "الطقس", "حاله الطقس", "حاله الجو", "الجو عامل ايه", "الجو عامل اي",
        "الجو النهارده", "درجه الحراره", "في مطر", "هتمطر", "weather",
    )
    if not any(t in norm for t in triggers):
        return None
    city = ""
    for ar_name, en_name in ARABIC_CITIES.items():
        if ar_name in norm:
            city = en_name
            break
    if not city:
        m = re.search(r"(?:طقس|الجو في|الحراره في)\s+([a-zA-Z ]{3,25})$", norm)
        if m:
            city = m.group(1).strip()
    await record_local_brain_hit(today_str)
    return await get_weather_report(user_id, city)
