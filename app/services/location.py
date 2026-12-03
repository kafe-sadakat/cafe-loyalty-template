"""
İşletme konumu ve türü (docs/LOCATION.md).

Müdür panelinde il → ilçe → açık adres → haritada iğne seçilir; işletme türü (sektör) mobil uygulamanın "Yeme-içme" /
"Bakım & esnaf" listelerini belirler. Değerler `settings` tablosunda tutulur:

    location_city, location_district, location_address, location_lat, location_lng, business_sector

`address` anahtarı KULLANILMAZ: eski "Hakkımızda" bölümünün temizliği (db.py) her açılışta o anahtarı siler.

Konum herkese açıktır (işletmenin kapısındaki adres): /api/home-data `info.location` ve /api/public-info (merkezi
işletme dizini) bunu yayınlar. Müşterinin konumu sunucuya hiç gelmez; mesafe uygulamada telefonda hesaplanır.
"""
from __future__ import annotations

import json
import math
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from app.db import get_all_settings, set_setting

DATA_FILE = Path(__file__).resolve().parent.parent / "static" / "data" / "tr_il_ilce.json"

# Mobil uygulamadaki VenueSector değerleriyle aynı (cafeDirectory.ts). Boş = belirtilmemiş (her listede görünür).
SECTORS: dict[str, str] = {
    "food_coffee": "Yeme-içme",
    "local_shop": "Bakım & esnaf",
}

# Türkiye'yi (adalar dahil) kaba sınırlayan kutu: iğne yanlışlıkla denize / başka ülkeye düşmesin.
LAT_MIN, LAT_MAX = 35.8, 42.2
LNG_MIN, LNG_MAX = 25.6, 44.9

ADDRESS_MAX = 200
SETTING_KEYS = (
    "location_city", "location_district", "location_address", "location_lat", "location_lng", "business_sector",
)


class LocationError(ValueError):
    """Panelde kullanıcıya gösterilecek Türkçe doğrulama hatası."""


@lru_cache(maxsize=1)
def provinces() -> tuple[dict[str, Any], ...]:
    """81 il (plaka sırasıyla): {plaka, il, lat, lng, ilceler[]}. Dosya statik olarak panele de sunulur."""
    with DATA_FILE.open(encoding="utf-8") as fh:
        data = json.load(fh)
    return tuple(data)


@lru_cache(maxsize=1)
def _district_index() -> dict[str, frozenset[str]]:
    return {p["il"]: frozenset(p["ilceler"]) for p in provinces()}


def _clean_text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _parse_coord(value: Any) -> Optional[float]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        num = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        raise LocationError("Konum koordinatı sayı olmalı.") from None
    if math.isnan(num) or math.isinf(num):
        raise LocationError("Konum koordinatı geçersiz.")
    return num


def validate(
    city: Any, district: Any, address: Any, lat: Any, lng: Any, sector: Any,
) -> dict[str, str]:
    """
    Paneldeki formu doğrular, `settings`'e yazılacak değerleri döner (hepsi metin). Konum alanlarının tümü boş = konumu
    kaldır. Kurallar: il listede olmalı; ilçe o ilin ilçesi olmalı; enlem/boylam ikisi birlikte verilir ve Türkiye
    içinde olmalı; iğne yoksa il + ilçe yine kaydedilebilir (uygulama haritada göstermez, listede "İlçe, İl" yazar).
    """
    city_s = _clean_text(city, 40)
    district_s = _clean_text(district, 40)
    address_s = _clean_text(address, ADDRESS_MAX)
    sector_s = _clean_text(sector, 20)
    lat_f, lng_f = _parse_coord(lat), _parse_coord(lng)

    if sector_s and sector_s not in SECTORS:
        raise LocationError("İşletme türü geçersiz.")

    if not (city_s or district_s or address_s or lat_f is not None or lng_f is not None):
        return {"location_city": "", "location_district": "", "location_address": "",
                "location_lat": "", "location_lng": "", "business_sector": sector_s}

    index = _district_index()
    if city_s not in index:
        raise LocationError("Önce il seçin.")
    if not district_s:
        raise LocationError("İlçe seçin.")
    if district_s not in index[city_s]:
        raise LocationError(f"{district_s}, {city_s} iline bağlı bir ilçe değil.")
    if (lat_f is None) != (lng_f is None):
        raise LocationError("Haritadaki konum eksik: enlem ve boylam birlikte gerekir.")
    if lat_f is not None and lng_f is not None:
        if not (LAT_MIN <= lat_f <= LAT_MAX and LNG_MIN <= lng_f <= LNG_MAX):
            raise LocationError("Haritadaki konum Türkiye sınırları dışında. İğneyi işletmenin üzerine taşıyın.")

    return {
        "location_city": city_s,
        "location_district": district_s,
        "location_address": address_s,
        # ~10 cm hassasiyet yeter; fazlası anlamsız
        "location_lat": "" if lat_f is None else f"{lat_f:.6f}",
        "location_lng": "" if lng_f is None else f"{lng_f:.6f}",
        "business_sector": sector_s,
    }


def save(conn: sqlite3.Connection, values: dict[str, str]) -> None:
    for key in SETTING_KEYS:
        set_setting(conn, key, values.get(key, ""))


def _float_or_none(raw: Optional[str]) -> Optional[float]:
    try:
        return float(raw) if raw not in (None, "") else None
    except (TypeError, ValueError):
        return None


def public_location(settings: dict[str, str]) -> Optional[dict[str, Any]]:
    """
    Müşteri uygulamasına / dizine açık konum. İl + ilçe yoksa None (eski kurulumlar ve konum girmemiş işletme).
    `lat`/`lng` iğne konmamışsa None: uygulama haritada göstermez, mesafe yazmaz.
    """
    city = (settings.get("location_city") or "").strip()
    district = (settings.get("location_district") or "").strip()
    if not city or not district:
        return None
    lat = _float_or_none(settings.get("location_lat"))
    lng = _float_or_none(settings.get("location_lng"))
    if lat is None or lng is None:
        lat = lng = None
    return {
        "city": city,
        "district": district,
        "address": (settings.get("location_address") or "").strip(),
        "lat": lat,
        "lng": lng,
    }


def public_sector(settings: dict[str, str]) -> str:
    value = (settings.get("business_sector") or "").strip()
    return value if value in SECTORS else ""


def admin_payload(conn: sqlite3.Connection) -> dict[str, Any]:
    """Müdür panelindeki form için mevcut değerler + türler."""
    s = get_all_settings(conn)
    return {
        "city": s.get("location_city", "") or "",
        "district": s.get("location_district", "") or "",
        "address": s.get("location_address", "") or "",
        "lat": _float_or_none(s.get("location_lat")),
        "lng": _float_or_none(s.get("location_lng")),
        "sector": public_sector(s),
        "sectors": [{"value": k, "label": v} for k, v in SECTORS.items()],
    }
