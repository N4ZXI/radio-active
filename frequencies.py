"""Built-in frequency libraries and airport lookup for the Insert menu."""

from __future__ import annotations

import json
import math
import os
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent
AIRPORTS_FILE = pathlib.Path(os.environ.get("RADIO_ACTIVE_DATA_DIR") or (ROOT / "data")) / "us_airports.json"

GMRS_SIMPLEX = [
    (1, 462.5625), (2, 462.5875), (3, 462.6125), (4, 462.6375),
    (5, 462.6625), (6, 462.6875), (7, 462.7125),
    (8, 467.5625), (9, 467.5875), (10, 467.6125), (11, 467.6375),
    (12, 467.6625), (13, 467.6875), (14, 467.7125),
    (15, 462.5500), (16, 462.5750), (17, 462.6000), (18, 462.6250),
    (19, 462.6500), (20, 462.6750), (21, 462.7000), (22, 462.7250),
]
GMRS_REPEATER = [(15, 462.5500), (16, 462.5750), (17, 462.6000), (18, 462.6250),
                 (19, 462.6500), (20, 462.6750), (21, 462.7000), (22, 462.7250)]
# Channels 23-30: simplex on the 467 MHz repeater input frequencies.
GMRS_INPUT_SIMPLEX = [(23, 467.5500), (24, 467.5750), (25, 467.6000), (26, 467.6250),
                      (27, 467.6500), (28, 467.6750), (29, 467.7000), (30, 467.7250)]

MURS = [
    ("MURS1", 151.8200), ("MURS2", 151.8800), ("MURS3", 151.9400),
    ("MURS4", 154.5700), ("MURS5", 154.6000),
]

HAM_SIMPLEX = [
    ("10M CALL", 29.60000, "FM"),
    ("6M CALL", 52.52500, "FM"),
    ("2M146.40", 146.40000, "FM"),
    ("2M146.46", 146.46000, "FM"),
    ("2M146.49", 146.49000, "FM"),
    ("2M CALL", 146.52000, "FM"),
    ("2M146.55", 146.55000, "FM"),
    ("2M146.58", 146.58000, "FM"),
    ("2M147.45", 147.45000, "FM"),
    ("2M147.52", 147.52000, "FM"),
    ("2M147.54", 147.54000, "FM"),
    ("1.25CALL", 223.50000, "FM"),
    ("70C CALL", 446.00000, "FM"),
    ("70C446.0", 446.02500, "FM"),
    ("70C446.5", 446.50000, "FM"),
    ("70C447.0", 447.00000, "FM"),
]

WEATHER = [
    ("WX1", 162.400), ("WX2", 162.425), ("WX3", 162.450), ("WX4", 162.475),
    ("WX5", 162.500), ("WX6", 162.525), ("WX7", 162.550),
]

AIR_TYPE_NAMES = {
    "TWR": "TWR", "ATIS": "ATI", "ASOS": "ASO", "AWOS": "AWO", "GND": "GND",
    "APP": "APP", "DEP": "DEP", "A/D": "APP", "CLD": "CLR", "UNI": "UNI", "CTAF": "CTF",
}
AIR_TYPE_ORDER = ["ATIS", "ASOS", "AWOS", "TWR", "GND", "A/D", "APP", "DEP", "CLD", "UNI", "CTAF"]
AIR_TYPE_LIMIT = {"TWR": 2, "ATIS": 1, "ASOS": 1, "AWOS": 1, "GND": 1, "APP": 2, "A/D": 2,
                  "DEP": 1, "CLD": 1, "UNI": 1, "CTAF": 1}


def _ch(name, rx, tx, mode="FM", power="High", skip=False):
    return {
        "name": name, "rx_mhz": rx, "tx_mhz": tx, "rx_tone": "", "tx_tone": "",
        "mode": mode, "power": power, "skip": skip, "pttid": "Off", "bcl": False, "freqhop": False,
        "empty": False,
    }


def libraries() -> dict:
    gmrs = [_ch(f"GMRS{n}", f, f, "FM", "Low" if 8 <= n <= 14 else "High") for n, f in GMRS_SIMPLEX]
    gmrs += [_ch(f"RPT{n}", f, round(f + 5.0, 4), "FM", "High") for n, f in GMRS_REPEATER]
    gmrs_plus = list(gmrs) + [
        _ch(f"GMRS{n}", f, f, "FM", "High") for n, f in GMRS_INPUT_SIMPLEX
    ]
    murs = [_ch(name, f, f, "NFM", "Low") for name, f in MURS]
    ham = [_ch(name, f, f, mode, "High") for name, f, mode in HAM_SIMPLEX]
    weather = [_ch(name, f, None, "NFM", "Low") for name, f in WEATHER]
    return {
        "gmrs": gmrs,
        "gmrs_plus": gmrs_plus,
        "murs": murs,
        "ham_simplex": ham,
        "weather": weather,
        "meta": {
            "gmrs": "22 GMRS simplex channels + 8 repeater channels (TX +5 MHz). Repeater tones are not included; set them with bulk edit.",
            "gmrs_plus": "GMRS plus channels 23-30: 8 more simplex channels on the 467 MHz repeater input frequencies, with the 22 simplex and 8 repeater channels.",
            "murs": "5 MURS channels, narrowband FM, low power.",
            "ham_simplex": "Common US FM simplex calling and chat frequencies. TX is blanked automatically when outside the radio's TX coverage.",
            "weather": "7 US NOAA Weather Radio channels. Receive only.",
        },
    }


def _load_airports() -> list[dict]:
    try:
        with open(AIRPORTS_FILE, encoding="utf-8") as f:
            return json.load(f)["airports"]
    except (OSError, ValueError, KeyError):
        return []


_AIRPORTS_CACHE: list[dict] | None = None


def _airports() -> list[dict]:
    global _AIRPORTS_CACHE
    if _AIRPORTS_CACHE is None:
        _AIRPORTS_CACHE = _load_airports()
    return _AIRPORTS_CACHE


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def local_air_channels(lat: float, lon: float, max_airports: int = 4, max_channels: int = 24) -> dict:
    """Return airport channels and airport summaries near a coordinate."""
    airports = _airports()
    if not airports:
        raise RuntimeError("Airport dataset is missing. Run tools/build_airports.py to rebuild it.")

    candidates = []
    for ap in airports:
        dist = haversine_km(lat, lon, ap["lat"], ap["lon"])
        if dist > 120.0:
            continue
        has_radio = any(f["type"] in ("TWR", "ATIS", "ASOS", "AWOS", "UNI", "CTAF") for f in ap["freqs"])
        if not has_radio:
            continue
        type_rank = {"large_airport": 0, "medium_airport": 1, "small_airport": 2}.get(ap["type"], 3)
        # Prefer served airports and larger fields; distance still dominates.
        score = dist + type_rank * 4.0 + (0 if ap["scheduled"] else 6.0)
        candidates.append((score, dist, ap))
    candidates.sort(key=lambda item: item[0])

    chosen = []
    seen_coords = set()
    for _score, dist, ap in candidates:
        key = (round(ap["lat"], 2), round(ap["lon"], 2), ap["ident"])
        if key in seen_coords:
            continue
        seen_coords.add(key)
        chosen.append((dist, ap))
        if len(chosen) >= max_airports:
            break

    channels = []
    summaries = []
    seen_freq_names = set()
    for dist, ap in chosen:
        summaries.append({
            "ident": ap["ident"], "name": ap["name"], "city": ap["city"], "state": ap["state"],
            "type": ap["type"], "distance_km": round(dist, 1),
            "distance_mi": round(dist * 0.621371, 1), "scheduled": ap["scheduled"],
        })
        type_counts: dict[str, int] = {}
        # Sort by airport frequency priority, then frequency.
        freqs = sorted(ap["freqs"], key=lambda f: (AIR_TYPE_ORDER.index(f["type"]) if f["type"] in AIR_TYPE_ORDER else 99, f["mhz"]))
        for freq in freqs:
            if len(channels) >= max_channels:
                break
            ftype = freq["type"]
            if type_counts.get(ftype, 0) >= AIR_TYPE_LIMIT.get(ftype, 1):
                continue
            label = AIR_TYPE_NAMES.get(ftype, ftype[:3])
            ident = ap["ident"][:4]
            name = f"{ident} {label}"[:8]
            key = (name, round(freq["mhz"], 3))
            if key in seen_freq_names:
                continue
            seen_freq_names.add(key)
            type_counts[ftype] = type_counts.get(ftype, 0) + 1
            channels.append({
                **_ch(name, freq["mhz"], None, "AM", "Low"),
                "airport": ap["ident"],
                "airport_name": ap["name"],
                "airport_distance_mi": round(dist * 0.621371, 1),
                "description": freq.get("desc") or ftype,
            })
    return {"channels": channels, "airports": summaries}
