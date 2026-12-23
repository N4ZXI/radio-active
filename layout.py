"""Portable channel layouts and conversion to a target radio's limits.

A layout file stores only channel data (no radio settings or EEPROM bytes).
On import, each channel is fitted to the target model:

* channels are placed in order into slots 1..N (extra channels are dropped);
* RX outside the target RX coverage is skipped;
* TX outside the target TX coverage, or on airband, is cleared (receive only);
* mode, power, tones, PTT ID and name are adjusted to supported values;
* settings, VFOs and FM presets of the target radio stay unchanged.

Model dictionaries can add ``name_length``, ``modes`` and ``tone_limits`` to
support other radios later without changing this module.
"""

from __future__ import annotations

from typing import Any

import h3

LAYOUT_FORMAT = "tidradio-channel-layout"
LAYOUT_VERSION = 1
CHANNEL_FIELDS = (
    "slot", "name", "rx_mhz", "tx_mhz", "rx_tone", "tx_tone",
    "mode", "power", "skip", "pttid", "bcl", "freqhop",
)
PTTID_OPTIONS = ("Off", "BOT", "EOT", "BOTH")


def empty_channel(slot: int) -> dict:
    return {
        "slot": slot, "empty": True, "rx_mhz": None, "tx_mhz": None, "name": "",
        "rx_tone": "", "tx_tone": "", "mode": "FM", "power": "Low", "skip": False,
        "pttid": "Off", "bcl": False, "freqhop": False,
    }


def clean_channel(ch: dict, slot: int | None = None) -> dict:
    """Return a channel dict with only portable fields."""
    out = {
        "slot": int(slot if slot is not None else ch.get("slot", 0) or 0),
        "name": str(ch.get("name") or ""),
        "rx_mhz": ch.get("rx_mhz"),
        "tx_mhz": ch.get("tx_mhz"),
        "rx_tone": str(ch.get("rx_tone") or ""),
        "tx_tone": str(ch.get("tx_tone") or ""),
        "mode": str(ch.get("mode") or "FM").upper(),
        "power": str(ch.get("power") or "Low"),
        "skip": bool(ch.get("skip")),
        "pttid": str(ch.get("pttid") or "Off"),
        "bcl": bool(ch.get("bcl")),
        "freqhop": bool(ch.get("freqhop")),
    }
    return out


def active_channels(channels: list[dict]) -> list[dict]:
    """Active channels in slot order, cleaned for a portable layout file."""
    items = []
    for index, ch in enumerate(channels or []):
        if not isinstance(ch, dict) or ch.get("empty"):
            continue
        try:
            rx = float(ch.get("rx_mhz"))
        except (TypeError, ValueError):
            continue
        if rx <= 0:
            continue
        slot = ch.get("slot")
        try:
            order = int(slot)
        except (TypeError, ValueError):
            order = 100000 + index
        items.append((order, index, ch))
    items.sort(key=lambda item: (item[0], item[1]))
    return [clean_channel(ch, slot=pos + 1) for pos, (_order, _index, ch) in enumerate(items)]


def _in_ranges(value: float, ranges: list[tuple[float, float]]) -> bool:
    return any(lo - 1e-9 <= value <= hi + 1e-9 for lo, hi in ranges)


def _num(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def _clean_name(name: str, model: dict, notes: list[str]) -> str:
    length = int(model.get("name_length", 8) or 8)
    charset = h3.TDH8_CHARSET
    cleaned = "".join(ch if ch in charset else " " for ch in str(name or ""))
    if len(str(name or "")) > length:
        notes.append(f"cut to {length} characters")
    cleaned = cleaned[:length].rstrip()
    if cleaned != str(name or "") and not any("cut to" in note for note in notes):
        notes.append("unsupported characters replaced")
    return cleaned


def _convert_tone(value, label: str, model: dict, notes: list[str]) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        encoded = h3.encode_tone(text)
    except Exception:
        notes.append(f"{label} tone cleared (not supported)")
        return ""
    canonical = h3.decode_tone(encoded)
    limits = model.get("tone_limits")
    if limits:
        lo, hi = float(limits.get("ctcss_min", 50.0)), float(limits.get("ctcss_max", 300.0))
        if canonical and not canonical.startswith("D"):
            hz = float(canonical)
            if hz < lo or hz > hi:
                notes.append(f"{label} tone cleared (outside {lo:.1f}-{hi:.1f} Hz)")
                return ""
    return canonical


def convert_channels(source_channels: list[Any], target_state: dict, model: dict) -> tuple[list[dict], dict]:
    """Fit portable channels to *model*.  Return (full slot list, report)."""
    slot_count = int(model["channels"])
    settings = target_state.get("settings") or {}
    tx220 = bool(settings.get("tx220")) if model.get("key") == "h3-ham" else False
    if model.get("rx_ranges") and model.get("tx_ranges"):
        rx_ranges = [(float(r[0]), float(r[1])) for r in model["rx_ranges"]]
        tx_ranges = [(float(r[0]), float(r[1])) for r in model["tx_ranges"]]
    else:
        rx_ranges = [(float(lo), float(hi)) for lo, hi, _label in h3.coverage_ranges(model, tx220)[0]]
        tx_ranges = [(float(lo), float(hi)) for lo, hi, _label in h3.coverage_ranges(model, tx220)[1]]
    power_levels = list(model.get("power_levels") or ["Low", "High"])
    modes = [str(m).upper() for m in (model.get("modes") or ["FM", "NFM", "AM"])]
    name_length = int(model.get("name_length", 8) or 8)

    ordered = []
    for index, ch in enumerate(source_channels or []):
        if not isinstance(ch, dict) or ch.get("empty"):
            continue
        rx = _num(ch.get("rx_mhz"))
        if rx is None:
            continue
        slot = ch.get("slot")
        try:
            order = int(slot)
        except (TypeError, ValueError):
            order = 100000 + index
        ordered.append((order, index, ch, rx))
    ordered.sort(key=lambda item: (item[0], item[1]))

    report: dict[str, Any] = {
        "target": {
            "model": model.get("name"), "variant": model.get("variant"), "key": model.get("key"),
            "channels": slot_count, "name_length": name_length, "power_levels": power_levels,
            "modes": modes, "rx_ranges": [list(r) for r in rx_ranges], "tx_ranges": [list(r) for r in tx_ranges],
        },
        "source_active": len(ordered),
        "imported": 0,
        "skipped": [],
        "beyond_limit": [],
        "changed": [],
    }
    channels = [empty_channel(slot) for slot in range(1, slot_count + 1)]

    for index, (_order, _index, src, rx) in enumerate(ordered):
        source_name = str(src.get("name") or "")
        source_slot = src.get("slot", index + 1)
        if not _in_ranges(rx, rx_ranges):
            report["skipped"].append({
                "source_slot": source_slot, "name": source_name, "rx_mhz": round(rx, 5),
                "reason": "RX frequency is outside the target radio's receive range",
            })
            continue
        # Pack placed channels in order with no gaps left by skipped channels.
        slot = report["imported"] + 1
        if slot > slot_count:
            report["beyond_limit"].append({"source_slot": source_slot, "name": source_name, "rx_mhz": rx})
            continue

        notes: list[str] = []
        air = 108.0 <= rx <= 136.0
        src_mode = str(src.get("mode") or "FM").upper()
        if src_mode not in modes:
            notes.append(f"mode {src_mode} changed to FM")
            src_mode = "FM"

        tx = _num(src.get("tx_mhz"))
        if air:
            had_tx = tx is not None
            tx = None
            mode = "AM" if "AM" in modes else next((m for m in modes if m != "AM"), "FM")
            if src_mode != mode:
                notes.append(f"mode changed to {mode} (airband receive only)")
            if had_tx and src_mode == mode:
                notes.append("TX blanked (airband is receive only)")
        else:
            if tx is not None and not _in_ranges(tx, tx_ranges):
                notes.append(f"TX {tx:.5f} MHz blanked (outside target TX range)")
                tx = None
            if src_mode == "AM":
                mode = "NFM" if "NFM" in modes else next((m for m in modes if m != "AM"), "FM")
                notes.append(f"mode AM changed to {mode} (AM is only for airband)")
            else:
                mode = src_mode
            if mode not in modes:
                mode = modes[0]

        power = str(src.get("power") or power_levels[0])
        if power not in power_levels:
            new_power = "Low" if "Low" in power_levels else power_levels[0]
            notes.append(f"power {power} changed to {new_power}")
            power = new_power

        name = _clean_name(source_name, model, notes)
        tx_tone = _convert_tone(src.get("tx_tone"), "TX", model, notes)
        rx_tone = _convert_tone(src.get("rx_tone"), "RX", model, notes)

        pttid = str(src.get("pttid") or "Off")
        if pttid not in PTTID_OPTIONS:
            notes.append("PTT ID reset to Off")
            pttid = "Off"

        target = {
            "slot": slot,
            "empty": False,
            "rx_mhz": round(rx, 5),
            "tx_mhz": round(tx, 5) if tx is not None else None,
            "name": name,
            "rx_tone": rx_tone,
            "tx_tone": tx_tone,
            "mode": mode,
            "power": power,
            "skip": bool(src.get("skip")),
            "pttid": pttid,
            "bcl": bool(src.get("bcl")),
            "freqhop": bool(src.get("freqhop")) and not air,
        }
        channels[slot - 1] = target
        report["imported"] += 1
        if notes:
            report["changed"].append({
                "slot": slot, "name": name, "rx_mhz": target["rx_mhz"], "changes": notes,
            })

    return channels, report
