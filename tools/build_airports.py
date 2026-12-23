#!/usr/bin/env python3
"""Build the compact U.S. airport-frequency dataset from OurAirports CSV data."""

from __future__ import annotations

import csv
import json
import pathlib
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "us_airports.json"
AIRPORTS_URL = "https://raw.githubusercontent.com/davidmegginson/ourairports-data/main/airports.csv"
FREQUENCIES_URL = "https://raw.githubusercontent.com/davidmegginson/ourairports-data/main/airport-frequencies.csv"

KEEP_TYPES = {"TWR", "ATIS", "ASOS", "AWOS", "GND", "APP", "DEP", "A/D", "CLD", "UNI", "CTAF"}
MAX_FREQS_PER_AIRPORT = 12


def download_rows(url: str) -> list[dict]:
    req = urllib.request.Request(url, headers={"User-Agent": "H3RadioProgrammer/1.0 (data build)"})
    with urllib.request.urlopen(req, timeout=120) as response:
        text = response.read().decode("utf-8-sig")
    return list(csv.DictReader(text.splitlines()))


def main() -> None:
    airports = download_rows(AIRPORTS_URL)
    frequencies = download_rows(FREQUENCIES_URL)
    freq_by_ref: dict[str, list[dict]] = {}
    for row in frequencies:
        ftype = (row.get("type") or "").strip().upper()
        if ftype not in KEEP_TYPES:
            continue
        raw = (row.get("frequency_mhz") or "").strip()
        if not raw:
            continue
        try:
            mhz = float(raw)
        except ValueError:
            continue
        if not (108.0 <= mhz <= 137.0):
            continue
        freq_by_ref.setdefault(row["airport_ref"], []).append({
            "type": ftype,
            "desc": (row.get("description") or "").strip()[:40],
            "mhz": mhz,
        })

    out = {}
    for row in airports:
        if row.get("iso_country") != "US":
            continue
        freqs = freq_by_ref.get(row["id"])
        if not freqs:
            continue
        try:
            lat = float(row["latitude_deg"])
            lon = float(row["longitude_deg"])
        except (TypeError, ValueError):
            continue
        # Deduplicate by type + frequency, and cap the row size.
        seen = set()
        cleaned = []
        for f in freqs:
            key = (f["type"], round(f["mhz"], 3))
            if key in seen:
                continue
            seen.add(key)
            cleaned.append(f)
        if len(cleaned) > MAX_FREQS_PER_AIRPORT:
            # Keep the most useful types first.
            order = {"ATIS": 0, "ASOS": 1, "AWOS": 1, "TWR": 2, "GND": 3, "APP": 4, "A/D": 5,
                     "DEP": 6, "CLD": 7, "UNI": 8, "CTAF": 9}
            cleaned.sort(key=lambda f: order.get(f["type"], 99))
            cleaned = cleaned[:MAX_FREQS_PER_AIRPORT]
        out[row["ident"]] = {
            "ident": row["ident"],
            "name": row["name"],
            "city": row.get("municipality") or "",
            "state": (row.get("iso_region") or "").replace("US-", ""),
            "type": row.get("type") or "",
            "scheduled": (row.get("scheduled_service") or "no") == "yes",
            "lat": lat,
            "lon": lon,
            "freqs": cleaned,
        }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"source": "OurAirports (public domain)", "airports": list(out.values())},
                              separators=(",", ":")))
    print(f"Wrote {len(out)} airports ({OUT.stat().st_size / 1024:.0f} KiB) to {OUT}")


if __name__ == "__main__":
    main()
