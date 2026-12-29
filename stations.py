"""ZIP lookup, FCC local FM station lookup, and local airport lookup."""

from __future__ import annotations

import json
import os
import pathlib
import re
import time

import requests

from frequencies import local_air_channels

ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE_FILE = pathlib.Path(os.environ.get("RADIO_ACTIVE_CACHE_DIR") or (ROOT / "cache")) / "fm_stations.json"
CACHE_TTL_SECONDS = 30 * 24 * 3600

ZIP_URL = "https://api.zippopotam.us/us/{zip}"
FCC_FMQ_URL = "https://transition.fcc.gov/fcc-bin/fmq"
USER_AGENT = "H3RadioProgrammer/1.0 (local desktop radio programmer)"

_ZIP_CACHE: dict[str, dict] = {}
_FCC_CACHE: dict[str, list[dict]] = {}


class LookupError_(Exception):
    """User-facing lookup error."""


def geocode_zip(zip_code: str) -> dict:
    zip_code = str(zip_code or "").strip()
    if not re.fullmatch(r"\d{5}", zip_code):
        raise LookupError_("Enter a 5-digit U.S. ZIP code.")
    if zip_code in _ZIP_CACHE:
        return _ZIP_CACHE[zip_code]
    try:
        r = requests.get(ZIP_URL.format(zip=zip_code), headers={"User-Agent": USER_AGENT}, timeout=12)
        r.raise_for_status()
        data = r.json()
        place = data["places"][0]
        result = {
            "zip": zip_code,
            "place": place.get("place name", ""),
            "state": place.get("state abbreviation", ""),
            "state_name": place.get("state", ""),
            "lat": float(place["latitude"]),
            "lon": float(place["longitude"]),
        }
    except LookupError_:
        raise
    except Exception as exc:
        raise LookupError_(f"Could not look up ZIP code {zip_code}: {exc}") from exc
    _ZIP_CACHE[zip_code] = result
    return result


def _load_cache() -> dict:
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_cache(cache: dict) -> None:
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, indent=1), encoding="utf-8")
        tmp.replace(CACHE_FILE)
    except OSError:
        pass


def parse_fcc_fm(text: str, limit: int = 25) -> list[dict]:
    """Parse the FCC FM Query pipe-delimited output into unique nearest stations."""
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        fields = line.strip("|").split("|")
        if len(fields) < 29:
            continue
        call = fields[0].strip()
        freq_text = fields[1].replace("MHz", "").strip()
        try:
            freq = float(freq_text)
        except ValueError:
            continue
        status = fields[8].strip()
        service = fields[2].strip()
        city = fields[9].strip()
        state = fields[10].strip()
        country = fields[11].strip()
        licensee = fields[26].strip()
        dist_text = fields[27].replace("km", "").strip()
        try:
            dist = float(dist_text)
        except ValueError:
            continue
        if not (76.0 <= freq <= 108.0):
            continue
        # Keep licensed stations first; construction permits are a fallback only.
        rows.append({
            "call": call, "freq_mhz": round(freq, 1), "city": city, "state": state,
            "country": country, "service": service, "status": status,
            "licensee": licensee, "distance_km": round(dist, 1),
            "distance_mi": round(dist * 0.621371, 1),
            "_licensed": status == "LIC",
        })

    licensed = [r for r in rows if r["_licensed"]]
    source = licensed if licensed else rows
    source.sort(key=lambda r: (r["distance_km"], r["freq_mhz"]))
    seen_freqs = set()
    unique = []
    for row in source:
        # Round to the FM channel raster (0.1 or 0.2 MHz); collapse duplicate records.
        key = round(row["freq_mhz"], 1)
        if key in seen_freqs:
            continue
        seen_freqs.add(key)
        unique.append({k: v for k, v in row.items() if not k.startswith("_")})
        if len(unique) >= limit:
            break
    return unique


def local_fm_stations(zip_code: str, limit: int = 25, radius_km: int = 80) -> dict:
    loc = geocode_zip(zip_code)
    cache_key = f"{zip_code}:{radius_km}:{limit}"
    now = time.time()

    cache = _load_cache()
    disk_entry = cache.get(cache_key)
    if disk_entry and now - disk_entry.get("fetched", 0) < CACHE_TTL_SECONDS:
        _FCC_CACHE[cache_key] = disk_entry["stations"]
        return {"location": loc, "stations": disk_entry["stations"], "source": "FCC FM Query (cached)",
                "radius_km": radius_km}

    if cache_key in _FCC_CACHE:
        return {"location": loc, "stations": _FCC_CACHE[cache_key], "source": "FCC FM Query (cached)",
                "radius_km": radius_km}

    params = {
        "centerLat": f"{loc['lat']:.6f}",
        "centerLon": f"{loc['lon']:.6f}",
        "list": "4",
        "radius": str(radius_km),
    }
    try:
        response = requests.get(FCC_FMQ_URL, params=params, headers={"User-Agent": USER_AGENT}, timeout=30)
        response.raise_for_status()
    except Exception as exc:
        # Fall back to an expired cache when the FCC site cannot be reached.
        if disk_entry and disk_entry.get("stations"):
            return {"location": loc, "stations": disk_entry["stations"],
                    "source": "FCC FM Query (stale cache; FCC unreachable)", "radius_km": radius_km}
        raise LookupError_(f"Could not reach the FCC FM station lookup: {exc}") from exc

    stations = parse_fcc_fm(response.text, limit=limit)
    if not stations:
        raise LookupError_(
            f"No licensed FM stations found within {radius_km} km of ZIP {zip_code}. "
            "The FCC lookup may be temporarily unavailable."
        )
    _FCC_CACHE[cache_key] = stations
    cache[cache_key] = {"fetched": now, "stations": stations, "zip": zip_code, "radius_km": radius_km}
    _save_cache(cache)
    return {"location": loc, "stations": stations, "source": "FCC FM Query", "radius_km": radius_km}


def local_air(zip_code: str, max_airports: int = 4) -> dict:
    loc = geocode_zip(zip_code)
    result = local_air_channels(loc["lat"], loc["lon"], max_airports=max_airports)
    if not result["channels"]:
        raise LookupError_(f"No airports with radio frequencies were found near ZIP {zip_code}.")
    return {"location": loc, **result, "source": "OurAirports"}
