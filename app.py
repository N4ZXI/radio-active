#!/usr/bin/env python3
"""Local web application for programming radios from Linux (offline model catalog)."""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import glob
import hashlib
import json
import logging
import os
import pathlib
import threading
import time
import webbrowser

import serial
from serial.tools import list_ports
from flask import Flask, jsonify, request, send_from_directory

import android_serial
import chirp_bridge
import frequencies
import h3
import layout
import models
import stations

APP_VERSION = "0.2.6"
ROOT = pathlib.Path(os.environ.get("RADIO_ACTIVE_ROOT") or pathlib.Path(__file__).resolve().parent)
BACKUP_DIR = pathlib.Path(os.environ.get("RADIO_ACTIVE_BACKUP_DIR") or (ROOT / "backups"))
STATIC_DIR = pathlib.Path(os.environ.get("RADIO_ACTIVE_STATIC_DIR") or (ROOT / "static"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
LOG = logging.getLogger("h3programmer")


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "error", probe: dict | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.probe = probe


# ---------------------------------------------------------------------------
# Demo radio (used only with --demo; lets the UI be tested without hardware)
# ---------------------------------------------------------------------------


class DemoRadio:
    port = "/dev/ttyUSB0 (demo)"
    ident = b"P31184\xff\xff"
    model = h3.MODELS[ident]
    key = "demo"

    def __init__(self):
        # Pure 8192-byte EEPROM layout, matching what the serial protocol sends.
        raw = bytearray(b"\xff" * h3.MEMSIZE)
        # Clear press keys, settings, VFO offsets and FM presets.
        for addr in range(0x0C90, 0x0D40):
            raw[addr] = 0
        raw[0x0CB0:0x0CB8] = b"\xff" * 8  # VFO offsets: none
        # DTMF/security blocks and flag regions start erased.
        raw[0x1800:0x1B40] = b"\xff" * (0x1B40 - 0x1800)
        raw[0x1900:0x1948] = b"\x00" * 0x48  # used, scan-add and FM-used flags
        raw[0x1950:0x1974] = b"\x00" * 36      # VFO A, VFO B, FM VFO
        raw[0x1C00:0x1C30] = b"\x00" * 48      # power-on messages
        raw[0x1B40:0x1B46] = b"DEMO1\xff"
        raw[0x1970:0x1974] = h3.bcd_encode(1047, 4)
        self.raw = self._seed(bytes(raw))

    def _seed(self, raw: bytes) -> bytearray:
        # Encoders use CHIRP image coordinates (EEPROM shifted by 8 bytes).
        raw = bytearray(h3.IMAGE_PREFIX) + bytearray(raw)
        model = self.model
        header = {
            "slot": 0, "empty": False, "rx_mhz": 0, "tx_mhz": 0, "name": "", "rx_tone": "", "tx_tone": "",
            "mode": "FM", "power": "High", "skip": False, "pttid": "Off", "bcl": False, "freqhop": False,
        }
        seed = []
        # GMRS + repeater rows
        lib = frequencies.libraries()
        for i, ch in enumerate(lib["gmrs"][:12], start=1):
            seed.append({**header, **ch, "skip": i in (11, 12)})
        for i, ch in enumerate(lib["murs"][:5], start=13):
            seed.append({**header, **ch, "tx_mhz": None})
        for i, ch in enumerate(lib["weather"][:5], start=18):
            seed.append({**header, **ch, "skip": i == 22})
        for i, ch in enumerate(lib["ham_simplex"][:5], start=23):
            seed.append({**header, **ch, "tx_mhz": None if ch["rx_mhz"] < 136 or ch["rx_mhz"] > 521 else ch["tx_mhz"]})
        air = [
            ("KJFK TWR", 119.1), ("KJFK GND", 121.9), ("KJFK ATI", 128.725), ("KJFK APP", 132.4),
            ("KLGA TWR", 118.7), ("KEWR TWR", 118.3), ("KJFK UNI", 122.95), ("KJFK CLR", 135.05),
        ]
        for name, freq in air:
            seed.append({**header, "name": name, "rx_mhz": freq, "tx_mhz": None, "mode": "AM", "power": "Low"})
        for i, ch in enumerate(seed, start=1):
            h3.encode_channel(raw, {**ch, "slot": i}, i, model)

        settings, _warnings = h3.decode_settings(bytes(raw), model)
        settings.update({
            "squelch": "3", "save": "1:3", "rogerprompt": "TONE1", "brightness": "4",
            "scanmode": "TO", "tot": "120S", "voxgain": "Off", "micgain": "5", "lang": "English",
            "fmworkmode": "CH", "fmroad": "2", "fmrec": True, "fmvfo": 104.7,
            "vfo_a_freq": 146.52, "vfo_a_offset": 0.0, "vfo_a_dir": "Off", "vfo_a_power": "High",
            "vfo_a_bw": "Wide", "vfo_a_bcl": False, "vfo_a_special": False, "aworkmode": "VFO",
            "vfo_b_freq": 462.5625, "vfo_b_offset": 5.0, "vfo_b_dir": "+", "vfo_b_power": "High",
            "vfo_b_bw": "Wide", "vfo_b_bcl": False, "vfo_b_special": False, "bworkmode": "VFO",
            "msg1": "TIDRADIO H3", "msg2": "DEMO MODE", "msg3": "",
        })
        h3.encode_settings(raw, settings, model)
        h3.encode_fm(raw, {"presets": [104.7, 101.9, 100.3, 92.3, 93.1, 96.7, 98.7, 103.5, 105.1, 106.7]}, model)
        return raw[h3.IMAGE_PREFIX:]

    def download(self) -> tuple[bytes, dict]:
        return bytes(self.raw), self.model

    def upload(self, raw: bytes) -> None:
        self.raw = bytearray(raw)


# ---------------------------------------------------------------------------
# Radio manager
# ---------------------------------------------------------------------------


def candidate_ports() -> list[str]:
    found: list[tuple[int, str, str]] = []
    seen = set()
    for info in list_ports.comports():
        device = info.device
        if device in seen:
            continue
        is_usb = (
            info.vid is not None
            or "USB" in (info.description or "").upper()
            or "/ttyUSB" in device
            or "/ttyACM" in device
            or "serial/by-id" in device
        )
        if not is_usb:
            continue
        # Prefer the CH340-style cable that ships with the H3.
        priority = 0 if getattr(info, "vid", None) == 0x1A86 else 1
        found.append((priority, device, info.description or "USB serial"))
        seen.add(device)
    for pattern in ("/dev/ttyUSB*", "/dev/ttyACM*"):
        for device in sorted(glob.glob(pattern)):
            if device not in seen:
                found.append((2, device, "USB serial"))
                seen.add(device)
    for item in android_serial.list_ports():
        device = item["device"]
        if device not in seen:
            found.append((0, device, item.get("description") or "Android USB serial"))
            seen.add(device)
    found.sort(key=lambda item: (item[0], item[1]))
    return [device for _p, device, _d in found]


def port_summaries() -> list[dict]:
    result = []
    seen = set()
    for info in list_ports.comports():
        device = info.device
        if not (info.vid is not None or "/ttyUSB" in device or "/ttyACM" in device):
            continue
        seen.add(device)
        result.append({
            "device": info.device,
            "description": info.description or "",
            "manufacturer": info.manufacturer or "",
            "product": info.product or "",
            "serial_number": info.serial_number or "",
            "hwid": info.hwid or "",
            "vid": f"{info.vid:04x}" if info.vid is not None else None,
            "pid": f"{info.pid:04x}" if info.pid is not None else None,
        })
    for item in android_serial.list_ports():
        device = item["device"]
        if device in seen:
            continue
        seen.add(device)
        result.append({
            "device": device,
            "description": item.get("description") or "Android USB serial",
            "manufacturer": "QinHeng Electronics",
            "product": "CH341 USB serial" if item.get("pid") == "5523" else "CH340 USB serial",
            "serial_number": "",
            "hwid": item.get("hwid") or "",
            "vid": item.get("vid"),
            "pid": item.get("pid"),
        })
    for device in candidate_ports():
        if device in seen:
            continue
        result.append({
            "device": device,
            "description": "USB serial",
            "manufacturer": "",
            "product": "",
            "serial_number": "",
            "hwid": "",
            "vid": None,
            "pid": None,
        })
    return result


def _write_backup(prefix: str, raw: bytes, state: dict | None = None) -> str:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    bin_path = BACKUP_DIR / f"{prefix}-{stamp}.bin"
    bin_path.write_bytes(raw)
    if state is not None:
        json_path = BACKUP_DIR / f"{prefix}-{stamp}.json"
        json_path.write_text(json.dumps(state, indent=1), encoding="utf-8")
    # Keep a convenient latest copy as well.
    (BACKUP_DIR / f"latest-{prefix}.bin").write_bytes(raw)
    return str(bin_path.relative_to(ROOT))


class RadioManager:
    def __init__(self, demo: bool = False):
        self.lock = threading.RLock()
        self.demo = demo
        self.demo_radio: DemoRadio | None = None
        self.radio = None
        self.raw: bytes | None = None
        self.model: dict | None = None
        self.ident: bytes | None = None
        self.port: str | None = None
        self.state: dict | None = None
        self.last_read_at: float | None = None
        self.detected: dict | None = None
        self.source: str | None = None  # "radio", "config" or "layout"
        self.loaded_name: str | None = None
        self.last_probe: dict = {}
        self.chirp_cache: dict | None = None
        # Check local model files first; no internet is used.
        try:
            models.refresh_h3_models()
        except Exception as exc:  # pragma: no cover - defensive
            LOG.warning("Could not load local models at startup: %s", exc)

    # -- internals ---------------------------------------------------------

    def _clear_loaded(self) -> None:
        self.radio = None
        self.raw = None
        self.model = None
        self.ident = None
        self.port = None
        self.state = None
        self.source = None
        self.loaded_name = None
        self.last_read_at = None

    def _demo_identity(self) -> dict:
        info = h3.identity_info(DemoRadio.port, DemoRadio.ident, h3.MODELS[DemoRadio.ident])
        info["firmware"] = "DEMO"
        info["firmware_hex"] = b"DEMO1\xff".hex()
        info["demo"] = True
        return info

    def _chirp_candidates(self, catalog: dict) -> list[dict]:
        """Ready CHIRP models in a sensible auto-detect order (one per driver)."""
        priority = [
            "tidradio-td-h8", "baofeng-bf-f8hp", "baofeng-uv-82", "baofeng-uv-5r",
            "baofeng-bf-888s", "tyt-th-uv88", "radioddity-db25-g", "kenwood-tk-270g",
        ]
        ready = [e for e in catalog["entries"] if e.get("supported") and e.get("driver") == "chirp"]
        by_id = {e["id"]: e for e in ready}
        ordered = [by_id[model_id] for model_id in priority if model_id in by_id]
        ordered += [e for e in ready if e not in ordered]
        result: list[dict] = []
        seen = set()
        for entry in ordered:
            driver = entry["runtime"].get("chirp_driver")
            if driver in seen:
                continue
            seen.add(driver)
            result.append(entry)
        return result

    def _probe_real(self, preferred_port: str | None = None, selected_model: dict | None = None):
        """Identify a connected radio with the installed drivers (TD-H3 and CHIRP)."""
        catalog = models.refresh_h3_models()
        ports = candidate_ports()
        if preferred_port and preferred_port in ports:
            ports = [preferred_port] + [p for p in ports if p != preferred_port]
        elif preferred_port:
            ports = [preferred_port] + ports
        summaries = port_summaries()
        base_probe = {
            "ports": summaries,
            "models": models.summary(catalog),
            "models_dir": catalog["display_dir"],
            "model_problems": catalog["problems"],
        }
        if not ports:
            self.last_probe = {**base_probe, "attempts": [], "unknown": []}
            raise ApiError(
                "No USB serial port found. Plug the programming cable into the computer and turn the radio on.",
                status=503, code="no_port", probe=self.last_probe,
            )
        attempts: list[dict] = []
        permission_errors: list[str] = []
        unknown: list[dict] = []
        mismatches: list[dict] = []

        h3_allowed = False
        chirp_entries: list[dict] = []
        if selected_model is not None:
            if selected_model.get("driver") == "td-h3":
                h3_allowed = True
            elif selected_model.get("driver") == "chirp":
                chirp_entries = [selected_model]
        else:
            h3_allowed = True
            chirp_entries = self._chirp_candidates(catalog)

        for port in ports:
            if h3_allowed:
                try:
                    radio = h3.H3Radio.identify(port)
                    ident = radio.ident
                    model = h3.MODELS[ident]
                    if selected_model is not None and selected_model.get("ident") != ident:
                        actual_name = f"{model['name']} {model['variant']}".strip()
                        expected_name = f"{selected_model['name']} {selected_model['variant']}".strip()
                        mismatches.append({
                            "port": port, "ident_hex": ident.hex(),
                            "actual": actual_name, "expected": expected_name,
                        })
                        attempts.append({
                            "port": port, "ident_hex": ident.hex(),
                            "result": f"radio is {actual_name}, not selected {expected_name}",
                        })
                        continue
                    self.last_probe = {
                        **base_probe,
                        "attempts": attempts + [{"port": port, "result": "detected", "ident_hex": ident.hex()}],
                        "unknown": unknown,
                        "mismatches": mismatches,
                    }
                    return port, ident, model, h3.identity_info(port, ident, model)
                except h3.RadioPermissionError as exc:
                    permission_errors.append(str(exc))
                    attempts.append({"port": port, "result": "permission denied"})
                    continue
                except h3.UnsupportedRadioIdent as exc:
                    ident_hex = exc.ident.hex()
                    unknown.append({"port": port, "ident_hex": ident_hex})
                    attempts.append({
                        "port": port, "ident_hex": ident_hex,
                        "result": f"radio ID {ident_hex} is not a TD-H3 model",
                    })
                except h3.NoRadioResponse:
                    if selected_model is not None:
                        attempts.append({"port": port, "result": "no answer from radio (TD-H3 driver)"})
                except h3.RadioError as exc:
                    attempts.append({"port": port, "result": str(exc)})

            for entry in chirp_entries:
                if chirp_bridge.is_cancelled():
                    self.last_probe = {**base_probe, "attempts": attempts, "unknown": unknown, "mismatches": mismatches}
                    raise ApiError("Detection cancelled.", status=409, code="cancelled")
                runtime = entry["runtime"]
                driver = runtime.get("chirp_driver") or runtime.get("key")
                label = f"{entry.get('name', 'radio')} {entry.get('variant', '')}".strip()
                try:
                    raw = chirp_bridge.download_port(port, driver)
                except chirp_bridge.ChirpCancelled:
                    attempts.append({"port": port, "result": f"{label} CHIRP driver: cancelled"})
                    self.last_probe = {**base_probe, "attempts": attempts, "unknown": unknown, "mismatches": mismatches}
                    raise ApiError("Detection cancelled.", status=409, code="cancelled")
                except chirp_bridge.ChirpPermissionError as exc:
                    permission_errors.append(str(exc))
                    attempts.append({"port": port, "result": "permission denied"})
                    break
                except chirp_bridge.ChirpNoResponse as exc:
                    attempts.append({
                        "port": port,
                        "result": f"no answer from radio ({label} CHIRP driver: {exc})",
                    })
                    continue
                except chirp_bridge.ChirpModelMismatch as exc:
                    attempts.append({"port": port, "result": f"{label} CHIRP driver: {exc}"})
                    mismatches.append({
                        "port": port, "ident_hex": "",
                        "actual": exc.actual or "a different or unknown radio",
                        "expected": label,
                    })
                    continue
                except Exception as exc:
                    msg = str(exc)
                    attempts.append({"port": port, "result": f"{label} CHIRP driver: {msg}"})
                    low = msg.lower()
                    if selected_model is not None and any(k in low for k in ("match", "identif", "wrong")):
                        mismatches.append({
                            "port": port, "ident_hex": "",
                            "actual": "a different or unknown radio", "expected": label,
                        })
                    continue
                self.chirp_cache = {"port": port, "driver": driver, "raw": raw}
                ident = chirp_bridge.pseudo_ident(driver)
                info = chirp_bridge.identity_info(port, runtime, ident)
                self.last_probe = {
                    **base_probe,
                    "attempts": attempts + [{"port": port, "result": "detected (CHIRP)", "ident_hex": ident.hex()}],
                    "unknown": unknown,
                    "mismatches": mismatches,
                }
                return port, ident, runtime, info

        self.last_probe = {"attempts": attempts, "unknown": unknown, "mismatches": mismatches, **base_probe}
        if permission_errors:
            raise ApiError(
                permission_errors[0] + " Then click Detect Radio. If the radio is on another port, check the cable.",
                status=403, code="permission", probe=self.last_probe,
            )
        if mismatches:
            first = mismatches[0]
            raise ApiError(
                f"The connected radio answered as {first['actual']}, not the selected {first['expected']}. "
                "Select the correct model, or choose Auto-detect, then detect again.",
                status=409, code="model_mismatch", probe=self.last_probe,
            )
        if unknown and selected_model is None:
            first = unknown[0]
            raise ApiError(
                f"A radio answered on {first['port']} with ID {first['ident_hex']}. "
                "No local model file matches this ID. Add a model file for this radio with Load Model File or in the models folder, then detect again. Detection is offline.",
                status=503, code="unsupported_radio", probe=self.last_probe,
            )
        details = ", ".join(
            p["device"] + (f" (USB {p['vid']}:{p['pid']})" if p.get("vid") else "")
            for p in summaries
        ) or ", ".join(ports)
        installed = ", ".join(models.SUPPORTED_DRIVERS)
        reference_count = sum(1 for entry in catalog["entries"] if not entry.get("supported"))
        reference_note = (
            f" {reference_count} reference model file(s) are listed, but they have no probe or read/write driver yet."
            if reference_count else ""
        )
        selected_note = ""
        if selected_model is not None:
            selected_note = (
                f" Selected {selected_model.get('name', 'radio')} {selected_model.get('variant', '')} ".strip()
                + " did not answer with its installed driver."
            )
        raise ApiError(
            f"Found USB serial port(s): {details}. No installed protocol driver answered.{selected_note} "
            f"Installed drivers: {installed}.{reference_note} "
            "Check that the radio is turned on and in programming mode, and that the cable is seated. "
            "A radio without an installed driver stays a reference listing. Detection is offline and checks local models first.",
            status=503, code="unsupported_radio", probe=self.last_probe,
        )

    def _mismatch_error(self, expected_ident: bytes | None, actual_ident: bytes | None) -> ApiError:
        expected = h3.MODELS.get(expected_ident, {}) if expected_ident else {}
        actual = h3.MODELS.get(actual_ident, {}) if actual_ident else {}
        expected_name = f"{expected.get('name', 'radio')} {expected.get('variant', '')}".strip()
        actual_name = f"{actual.get('name', 'radio')} {actual.get('variant', '')}".strip()
        return ApiError(
            f"This configuration was saved for {expected_name}, but the connected radio is {actual_name}. "
            "Writing was stopped before any data was sent.",
            status=409, code="radio_mismatch",
        )

    def detect(self, selected_model_id: str | None = None) -> dict:
        """Identify the connected radio only.  No EEPROM memory is read; no internet is used."""
        with self.lock:
            self.chirp_cache = None
            catalog = models.refresh_h3_models()
            base_extra = {
                "offline": True,
                "models": models.summary(catalog),
                "models_dir": catalog["display_dir"],
                "model_problems": catalog["problems"],
            }
            selected = None
            if selected_model_id:
                selected = next((entry for entry in catalog["entries"] if entry["id"] == selected_model_id), None)
                if selected is None:
                    return {
                        "demo": self.demo, "checked": True, "detected": False, "code": "unknown_model",
                        "message": (
                            f"The selected local model '{selected_model_id}' was not found. "
                            "Load the model file again, or choose Auto-detect."
                        ),
                        "ports": port_summaries(), "candidates": candidate_ports(),
                        "attempts": [], "unknown": [], "selected_model": None, **base_extra,
                    }
            selected_public = models.summary({"entries": [selected]})[0] if selected else None
            if selected is not None and not selected.get("supported"):
                ports = port_summaries()
                attempts = [
                    {"port": p["device"], "result": "not probed: no driver installed for selected model"}
                    for p in ports
                ]
                label = f"{selected['name']} {selected['variant']}".strip()
                notes = selected.get("protocol_notes") or "This radio family needs its own protocol driver."
                sources = selected.get("driver_sources") or []
                driver_status = selected.get("driver_status") or ""
                driver_note = ""
                if driver_status == "open_source_available" and sources:
                    source = sources[0]
                    project = source.get("project") or "an open-source project"
                    driver_note = f" Public stock driver exists in {project}"
                    if source.get("file"):
                        driver_note += f" ({source['file']})"
                    if source.get("url"):
                        driver_note += f", {source['url']}"
                    driver_note += "; it is not integrated into Radio-Active yet."
                elif driver_status == "no_public_driver_found":
                    driver_note = (
                        " No public open-source stock driver was found for this model; "
                        "vendor CPS or a protocol capture is needed."
                    )
                    detail = (selected.get("driver_note") or "").strip()
                    if detail:
                        driver_note += " " + detail
                return {
                    "demo": self.demo, "checked": True, "detected": False, "code": "driver_missing",
                    "message": (
                        f"Selected {label}. This is a reference listing only. {notes}{driver_note} "
                        "No protocol driver is installed, so detection cannot probe, read or write this radio yet. "
                        "Pick Auto-detect to check installed drivers, or add a Python protocol driver for this model."
                    ),
                    "ports": ports, "candidates": candidate_ports(), "attempts": attempts, "unknown": [],
                    "selected_model": selected_public, **base_extra,
                }
            if self.demo:
                if selected is not None and selected.get("ident") != DemoRadio.ident:
                    demo_model = h3.MODELS[DemoRadio.ident]
                    return {
                        "demo": True, "checked": True, "detected": False, "code": "model_mismatch",
                        "message": (
                            f"The demo radio is {demo_model['name']} {demo_model['variant']}, not the selected "
                            f"{selected['name']} {selected['variant']}. Select the demo model, or choose Auto-detect."
                        ),
                        "ports": [], "candidates": [], "attempts": [], "unknown": [],
                        "selected_model": selected_public, **base_extra,
                    }
                info = self._demo_identity()
                self.detected = info
                return {
                    "demo": True, "checked": True, "detected": True, "port": DemoRadio.port,
                    "radio": info, "ports": [], "candidates": [], "attempts": [], "unknown": [],
                    "selected_model": selected_public, **base_extra,
                    "message": f"Detected {info['model']} {info['variant']} on {info['port']}. Nothing has been read yet.",
                }
            try:
                port, ident, model, info = self._probe_real(self.port, selected_model=selected)
            except ApiError as exc:
                self.detected = None
                probe = exc.probe or self.last_probe or {}
                message = "Detection cancelled. The radio was told to leave programming mode." if exc.code == "cancelled" else exc.message
                return {
                    "demo": False, "checked": True, "detected": False, "code": exc.code,
                    "message": message, "ports": port_summaries(), "candidates": candidate_ports(),
                    "attempts": probe.get("attempts", []),
                    "unknown": probe.get("unknown", []),
                    "mismatches": probe.get("mismatches", []),
                    "selected_model": selected_public,
                    "offline": True,
                    "models": probe.get("models", base_extra["models"]),
                    "models_dir": probe.get("models_dir", base_extra["models_dir"]),
                    "model_problems": probe.get("model_problems", base_extra["model_problems"]),
                }
            if self.source in ("radio", "layout") and (self.ident != ident or (self.port and self.port != port)):
                self._clear_loaded()
            self.detected = info
            probe = self.last_probe or {}
            return {
                "demo": False, "checked": True, "detected": True, "port": port, "radio": info,
                "ports": port_summaries(), "candidates": candidate_ports(),
                "attempts": probe.get("attempts", []), "unknown": probe.get("unknown", []),
                "selected_model": selected_public,
                "offline": True,
                "models": probe.get("models", base_extra["models"]),
                "models_dir": probe.get("models_dir", base_extra["models_dir"]),
                "model_problems": probe.get("model_problems", base_extra["model_problems"]),
                "message": f"Detected {info['model']} {info['variant']} on {port}. Nothing has been read yet.",
            }

    # -- internal radio access --------------------------------------------
    def _read_demo(self):
        if self.demo_radio is None:
            self.demo_radio = DemoRadio()
        raw, model = self.demo_radio.download()
        return self.demo_radio, raw, model, DemoRadio.port, DemoRadio.ident

    def _chirp_model_for_detection(self, catalog: dict) -> dict | None:
        detected = self.detected or {}
        driver = detected.get("chirp_driver")
        if not driver:
            return None
        model_id = detected.get("model_id")
        for entry in catalog["entries"]:
            if entry.get("driver") != "chirp" or not entry.get("supported"):
                continue
            if model_id and entry["id"] == model_id:
                return entry["runtime"]
            if entry["runtime"].get("chirp_driver") == driver:
                return entry["runtime"]
        return None

    def _read_real(self, preferred_port: str | None = None):
        catalog = models.refresh_h3_models()
        ports = candidate_ports()
        if preferred_port and preferred_port in ports:
            ports = [preferred_port] + [p for p in ports if p != preferred_port]
        elif preferred_port:
            ports = [preferred_port] + ports
        if not ports:
            raise ApiError(
                "No USB serial port found. Plug the programming cable into the computer and turn the radio on.",
                status=503, code="no_port",
            )

        chirp_model = None
        if self.model and self.model.get("driver") == "chirp":
            chirp_model = self.model
        else:
            chirp_model = self._chirp_model_for_detection(catalog)
        if chirp_model is not None:
            driver = chirp_model.get("chirp_driver") or chirp_model.get("key")
            port = preferred_port or self.port or (self.detected or {}).get("port") or ports[0]
            raw = None
            cache = self.chirp_cache
            if cache and cache.get("port") == port and cache.get("driver") == driver:
                raw = cache.get("raw")
            if raw is None:
                try:
                    raw = chirp_bridge.download_port(port, driver)
                except chirp_bridge.ChirpCancelled as exc:
                    raise ApiError("Read cancelled. The radio was told to leave programming mode.", 409, "cancelled") from exc
                except chirp_bridge.ChirpPermissionError as exc:
                    raise ApiError(str(exc) + " Then click Retry. If the radio is on another port, check the cable.", 403, "permission") from exc
                except Exception as exc:
                    raise ApiError(
                        f"Could not read {chirp_model.get('name', 'radio')} with its CHIRP driver: {exc}. "
                        "Check that the radio is switched on, the cable is fully seated, and the radio is not busy transmitting.",
                        status=503, code="no_radio",
                    ) from exc
            self.chirp_cache = {"port": port, "driver": driver, "raw": raw}
            radio = chirp_bridge.ChirpRadio(port, driver, raw)
            return radio, raw, chirp_model, port, radio.ident

        attempts: list[dict] = []
        permission_errors: list[str] = []
        for port in ports:
            try:
                radio, raw, model = h3.H3Radio.download_port(port)
                return radio, raw, model, port, radio.ident
            except h3.RadioPermissionError as exc:
                permission_errors.append(str(exc))
                attempts.append({"port": port, "result": "permission denied"})
                continue
            except h3.NoRadioResponse:
                attempts.append({"port": port, "result": "no answer"})
                continue
            except h3.RadioError as exc:
                attempts.append({"port": port, "result": str(exc)})
                continue
        if permission_errors:
            raise ApiError(
                permission_errors[0] + " Then click Retry. If the radio is on another port, check the cable.",
                status=403, code="permission",
            )
        detail = "; ".join(f"{a['port']}: {a['result']}" for a in attempts)
        raise ApiError(
            "No installed local radio model answered. Check that the radio is switched on, the cable is fully seated, "
            "and the radio is not busy transmitting. Select a ready model and click Detect Radio first. "
            f"Tried: {detail or 'no ports'}",
            status=503, code="no_radio",
        )

    def _store(self, radio, raw, model, port, ident):
        if model.get("driver") == "chirp":
            state = chirp_bridge.decode_state(raw, model, port, ident)
        else:
            state = h3.decode_state(raw, model, port, ident)
        self.radio = radio
        self.raw = raw
        self.model = model
        self.ident = ident
        self.port = port
        self.state = state
        self.last_read_at = time.time()
        return state

    # -- public operations -------------------------------------------------
    def cancel(self) -> dict:
        """Ask the current radio operation to stop."""
        chirp_bridge.cancel_operation()
        return {"cancelled": True}

    def read(self) -> dict:
        with self.lock:
            if self.demo:
                radio, raw, model, port, ident = self._read_demo()
            else:
                radio, raw, model, port, ident = self._read_real(self.port)
            state = self._store(radio, raw, model, port, ident)
            self.source = "radio"
            self.loaded_name = None
            self.detected = state["radio"]
            try:
                _write_backup("read", raw)
            except OSError as exc:
                LOG.warning("Could not write read backup: %s", exc)
            state["message"] = f"Read {len(state['channels'])} channel slots and settings from {state['radio']['model']} ({state['radio']['variant']})."
            return state

    def write(self, incoming: dict) -> dict:
        with self.lock:
            if self.raw is None or self.model is None or self.state is None:
                raise ApiError(
                    "Read the radio, or load a configuration or channel layout, before writing.",
                    status=409, code="not_read",
                )
            if self.model.get("driver") == "chirp":
                return self._write_chirp(incoming)
            try:
                new_raw = h3.encode_state(self.raw, incoming, self.model)
            except h3.RadioValidationError as exc:
                raise ApiError(str(exc), status=400, code="validation") from exc

            target_radio = self.radio
            target_port = self.port
            target_ident = self.ident
            target_model = self.model
            backup_raw = self.raw
            backup_state: dict | None = None

            if self.demo:
                if self.ident != DemoRadio.ident:
                    raise self._mismatch_error(self.ident, DemoRadio.ident)
                radio, current_raw, model, _demo_port, _demo_ident = self._read_demo()
                target_radio, target_port, target_ident, target_model = radio, DemoRadio.port, DemoRadio.ident, model
                if self.source == "config":
                    backup_raw = current_raw
                    backup_state = h3.decode_state(current_raw, model, DemoRadio.port, DemoRadio.ident)
            else:
                # A loaded configuration file carries its own image; read the target
                # radio first for its identity and for a safe pre-write backup.
                if self.source == "config" or target_radio is None or self.source not in ("radio", "layout"):
                    preferred = self.port
                    if self.detected and self.detected.get("ident_hex") == (self.ident or b"").hex():
                        preferred = self.detected.get("port") or preferred
                    radio, current_raw, model, port, ident = self._read_real(preferred)
                    if ident != self.ident:
                        raise self._mismatch_error(self.ident, ident)
                    target_radio, target_port, target_ident, target_model = radio, port, ident, model
                    backup_raw = current_raw
                    backup_state = h3.decode_state(current_raw, model, port, ident)

            if backup_state is None:
                backup_state = h3.decode_state(
                    backup_raw, target_model, target_port or "(unknown)", target_ident or b"",
                )
            # Back up exactly what is on the radio now, before changing anything.
            backup_rel = _write_backup("pre-write", backup_raw, backup_state)
            started = time.time()
            if self.demo:
                target_radio.upload(bytes(new_raw))
            else:
                try:
                    target_radio.upload(bytes(new_raw), expected_ident=target_ident)
                except h3.RadioPermissionError as exc:
                    raise ApiError(str(exc), status=403, code="permission") from exc
                except h3.RadioModelMismatch as exc:
                    raise ApiError(str(exc), status=409, code="radio_mismatch") from exc
                except h3.RadioError as exc:
                    raise ApiError(
                        f"Write failed: {exc}. A backup of the previous radio contents is saved at {backup_rel}. "
                        "You can read the radio again and retry.",
                        status=502, code="write_failed",
                    ) from exc

            # Read the radio back from scratch and compare all 8192 bytes.
            readback = None
            read_error = None
            for attempt in range(3):
                try:
                    if self.demo:
                        radio, rb_raw, model = self.demo_radio, bytes(self.demo_radio.raw), target_model
                        port, ident = DemoRadio.port, DemoRadio.ident
                    else:
                        radio, rb_raw, model = h3.H3Radio.download_port(target_port)
                        port, ident = target_port, radio.ident
                        if ident != target_ident:
                            raise h3.RadioModelMismatch("The radio changed during the write.")
                    readback = rb_raw
                    break
                except Exception as exc:  # noqa: BLE001 - report the failed verification
                    read_error = str(exc)
                    time.sleep(0.8 + attempt * 0.6)

            if readback is None:
                raise ApiError(
                    f"Data was written, but the radio did not answer for verification ({read_error}). "
                    f"A pre-write backup is at {backup_rel}. Turn the radio off and on, then click Read to check it.",
                    status=502, code="verify_unreachable",
                )

            expected = bytes(new_raw)
            diffs = []
            for addr, (a, b) in enumerate(zip(expected, readback)):
                if a != b:
                    diffs.append({"address": f"0x{addr:04X}", "expected": f"{a:02X}", "actual": f"{b:02X}"})
            verified = not diffs

            # Whatever the radio now contains becomes the new baseline.
            state = self._store(radio, readback, model, port, ident)
            self.source = "radio"
            self.loaded_name = None
            self.detected = state["radio"]
            elapsed = time.time() - started
            verification = {
                "bytes_compared": h3.MEMSIZE,
                "mismatch_count": len(diffs),
                "mismatches": diffs[:24],
                "elapsed_seconds": round(elapsed, 2),
                "backup": backup_rel,
            }
            if verified:
                state["message"] = (
                    f"Wrote and verified all {h3.MEMSIZE} bytes in {elapsed:.1f} s. "
                    "The radio read-back matches the edited configuration exactly."
                )
                _write_backup("verified", readback)
            else:
                state["message"] = (
                    f"Write finished, but verification found {len(diffs)} differing byte(s). "
                    f"The first differences are shown below. Your pre-write backup is at {backup_rel}."
                )
            return {
                "ok": verified,
                "verified": verified,
                "message": state["message"],
                "verification": verification,
                "state": state,
                "backup": backup_rel,
            }

    def _write_chirp(self, incoming: dict) -> dict:
        model = self.model
        driver = model.get("chirp_driver") or model.get("key")
        try:
            new_raw = chirp_bridge.encode_state(self.raw, incoming, model)
        except chirp_bridge.ChirpValidationError as exc:
            raise ApiError(str(exc), 400, "validation") from exc
        target_port = self.port or (self.detected or {}).get("port")
        if not target_port:
            ports = candidate_ports()
            target_port = ports[0] if ports else None
        if not target_port:
            raise ApiError(
                "No USB serial port found. Plug in the programming cable and turn the radio on.",
                503, "no_port",
            )
        detected = self.detected or {}
        model_id = model.get("model_id")
        detected_same = (
            detected.get("chirp_driver") == driver
            and (not model_id or not detected.get("model_id") or detected.get("model_id") == model_id)
        )
        if detected and not detected_same:
            raise ApiError(
                f"This configuration was saved for {model.get('name')} {model.get('variant', '')}, but the detected "
                f"radio is {detected.get('model')} {detected.get('variant', '')}. Writing was stopped before any data was sent.",
                409, "radio_mismatch",
            )
        backup_raw = self.raw
        backup_state = None
        if self.source == "config" or self.radio is None or self.source not in ("radio", "layout"):
            try:
                backup_raw = chirp_bridge.download_port(target_port, driver)
            except chirp_bridge.ChirpCancelled as exc:
                raise ApiError("Write cancelled before any data was written.", 409, "cancelled") from exc
            except chirp_bridge.ChirpPermissionError as exc:
                raise ApiError(str(exc), 403, "permission") from exc
            except Exception as exc:
                raise ApiError(
                    f"Could not read the radio before writing: {exc}. Nothing was written.",
                    503, "no_radio",
                ) from exc
        try:
            backup_state = chirp_bridge.decode_state(
                backup_raw, model, target_port, chirp_bridge.pseudo_ident(driver)
            )
        except Exception:
            backup_state = None
        backup_rel = _write_backup("pre-write", backup_raw, backup_state)
        started = time.time()
        try:
            chirp_bridge.upload_port(target_port, driver, bytes(new_raw))
        except chirp_bridge.ChirpCancelled as exc:
            raise ApiError(
                "Write cancelled. The radio may hold only part of the new data. "
                f"Read the radio before you use it. A pre-write backup is at {backup_rel}.",
                409, "cancelled",
            ) from exc
        except chirp_bridge.ChirpPermissionError as exc:
            raise ApiError(str(exc), 403, "permission") from exc
        except Exception as exc:
            raise ApiError(
                f"Write failed: {exc}. A backup of the previous radio contents is saved at {backup_rel}. "
                "You can read the radio again and retry.",
                502, "write_failed",
            ) from exc
        readback = None
        read_error = None
        for attempt in range(3):
            try:
                readback = chirp_bridge.download_port(target_port, driver)
                break
            except chirp_bridge.ChirpCancelled as exc:
                raise ApiError(
                    "Verification cancelled after the write. "
                    f"Read the radio to check its contents. A pre-write backup is at {backup_rel}.",
                    409, "cancelled",
                ) from exc
            except Exception as exc:
                read_error = str(exc)
                time.sleep(0.8 + attempt * 0.6)
        if readback is None:
            raise ApiError(
                f"Data was written, but the radio did not answer for verification ({read_error}). "
                f"A pre-write backup is at {backup_rel}. Turn the radio off and on, then click Read to check it.",
                502, "verify_unreachable",
            )
        expected = bytes(new_raw)
        diffs = []
        for addr, (a, b) in enumerate(zip(expected, readback)):
            if a != b:
                diffs.append({"address": f"0x{addr:04X}", "expected": f"{a:02X}", "actual": f"{b:02X}"})
        verified = not diffs and len(expected) == len(readback)
        ident = chirp_bridge.pseudo_ident(driver)
        radio = chirp_bridge.ChirpRadio(target_port, driver, readback)
        state = self._store(radio, readback, model, target_port, ident)
        self.source = "radio"
        self.loaded_name = None
        self.detected = state["radio"]
        elapsed = time.time() - started
        verification = {
            "bytes_compared": len(expected),
            "mismatch_count": len(diffs),
            "mismatches": diffs[:24],
            "elapsed_seconds": round(elapsed, 2),
            "backup": backup_rel,
        }
        if verified:
            state["message"] = (
                f"Wrote and verified all {len(expected)} bytes in {elapsed:.1f} s. "
                "The radio read-back matches the edited configuration exactly."
            )
            _write_backup("verified", readback)
        else:
            state["message"] = (
                f"Write finished, but verification found {len(diffs)} differing byte(s) "
                f"(image sizes: sent {len(expected)}, read {len(readback)}). "
                f"The first differences are shown below. Your pre-write backup is at {backup_rel}."
            )
        return {
            "ok": verified,
            "verified": verified,
            "message": state["message"],
            "verification": verification,
            "state": state,
            "backup": backup_rel,
        }

    def _export_chirp_config(self, incoming: dict | None = None) -> dict:
        state_in = incoming if isinstance(incoming, dict) and "channels" in incoming else self.state
        try:
            raw = bytes(chirp_bridge.encode_state(self.raw, state_in, self.model))
        except chirp_bridge.ChirpValidationError as exc:
            raise ApiError(str(exc), 400, "validation") from exc
        port = (self.state.get("radio") or {}).get("port") or "(saved configuration)"
        canonical = chirp_bridge.decode_state(raw, self.model, port, self.ident)
        saved_state = {
            "channels": canonical["channels"],
            "settings": canonical["settings"],
            "fm": canonical["fm"],
            "radio": canonical["radio"],
            "warnings": canonical["warnings"],
        }
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
        variant = str(canonical["radio"].get("variant") or "radio").lower().replace(" ", "-")
        doc = {
            "format": "radio-active-config",
            "version": 1,
            "app": "Radio-Active",
            "description": (
                f"Complete {self.model.get('name')} configuration: channels, settings and "
                f"the full {len(raw)}-byte memory image."
            ),
            "saved_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "radio": canonical["radio"],
            "image": {
                "encoding": "base64",
                "length": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "data": base64.b64encode(raw).decode("ascii"),
            },
            "state": saved_state,
        }
        return {"document": doc, "filename": f"radio-config-{variant}-{stamp}.json"}

    def _load_chirp_config(self, doc: dict, filename: str | None = None) -> dict:
        try:
            version = int(doc.get("version", 0))
        except (TypeError, ValueError):
            version = 0
        if version != 1:
            raise ApiError(f"Unsupported configuration file version ({doc.get('version')!r}).", 400, "bad_file")
        image = doc.get("image")
        if not isinstance(image, dict) or image.get("encoding") != "base64" or not image.get("data"):
            raise ApiError("The configuration file has no radio memory image.", 400, "bad_file")
        try:
            raw = base64.b64decode(str(image.get("data")), validate=True)
        except Exception as exc:
            raise ApiError("The configuration file image is not valid base64 data.", 400, "bad_file") from exc
        expected_hash = str(image.get("sha256") or "").lower()
        if expected_hash and expected_hash != hashlib.sha256(raw).hexdigest():
            raise ApiError("The configuration file is damaged: its checksum does not match.", 400, "bad_file")
        radio_meta = doc.get("radio") if isinstance(doc.get("radio"), dict) else {}
        model_id = str(radio_meta.get("model_id") or "")
        chirp_driver = str(radio_meta.get("chirp_driver") or "")
        catalog = models.refresh_h3_models()
        entry = None
        for item in catalog["entries"]:
            if item.get("driver") != "chirp" or not item.get("supported"):
                continue
            if model_id and item["id"] == model_id:
                entry = item
                break
            if chirp_driver and item["runtime"].get("chirp_driver") == chirp_driver:
                entry = item
                break
        if entry is None:
            raise ApiError(
                "This configuration was saved for a radio model that is not installed. "
                "Load the model file for that radio, then load the configuration again.",
                400, "unsupported_radio",
            )
        model = entry["runtime"]
        driver = model.get("chirp_driver") or model.get("key")
        label = f"{model['name']} {model['variant']}".strip()
        with self.lock:
            target = self.detected
            compatible: bool | None = None
            port = "(loaded from file)"
            extra_warnings: list[str] = []
            if target:
                same = (
                    (target.get("model_id") == model.get("model_id"))
                    or (target.get("chirp_driver") and target.get("chirp_driver") == driver)
                )
                if same:
                    compatible = True
                    port = target.get("port") or port
                else:
                    compatible = False
                    target_label = f"{target.get('model', 'radio')} {target.get('variant', '')}".strip()
                    extra_warnings.append(
                        f"This file is for {label}, but the detected radio is {target_label}. Writing is blocked for safety."
                    )
            try:
                state = chirp_bridge.decode_state(raw, model, port, chirp_bridge.pseudo_ident(driver))
            except Exception as exc:
                raise ApiError(f"Could not decode this configuration: {exc}", 400, "bad_file") from exc
            active = sum(1 for c in state["channels"] if not c.get("empty"))
            settings_count = len(state.get("setting_defs") or [])
            if compatible is True:
                msg = (
                    f"Loaded complete configuration for {label}: {active} active channels and {settings_count} settings. "
                    "The connected radio matches. Click Write & Verify to send it."
                )
            elif compatible is False:
                msg = (
                    f"Loaded complete configuration for {label}: {active} active channels. "
                    "The detected radio does not match, so writing is blocked."
                )
            else:
                msg = (
                    f"Loaded complete configuration for {label}: {active} active channels and {settings_count} settings. "
                    "No matching radio is detected yet; connect it and click Write & Verify."
                )
            state["message"] = msg
            self.raw = raw
            self.model = model
            self.ident = chirp_bridge.pseudo_ident(driver)
            self.state = state
            self.radio = None
            self.port = port if compatible else None
            self.source = "config"
            self.loaded_name = filename or str(doc.get("saved_at") or "configuration")
            self.last_read_at = None
            return {
                "state": state,
                "compatible": compatible,
                "message": msg,
                "warnings": extra_warnings + list(state.get("warnings") or []),
                "label": label,
                "filename": self.loaded_name,
            }

    def export_config(self, incoming: dict | None = None) -> dict:
        """Build a complete, self-contained configuration file for this radio."""
        with self.lock:
            if self.raw is None or self.model is None or self.state is None or not self.ident:
                raise ApiError("Read the radio or load a configuration before saving it.", 409, "not_loaded")
            if self.model.get("driver") == "chirp":
                return self._export_chirp_config(incoming)
            state_in = incoming if isinstance(incoming, dict) and "channels" in incoming else self.state
            try:
                raw = bytes(h3.encode_state(self.raw, state_in, self.model))
            except h3.RadioValidationError as exc:
                raise ApiError(str(exc), status=400, code="validation") from exc
            port = (self.state.get("radio") or {}).get("port") or "(saved configuration)"
            canonical = h3.decode_state(raw, self.model, port, self.ident)
            saved_state = {
                "channels": canonical["channels"],
                "settings": canonical["settings"],
                "fm": canonical["fm"],
                "radio": canonical["radio"],
                "warnings": canonical["warnings"],
            }
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
            variant = str(canonical["radio"].get("variant") or "radio").lower().replace(" ", "-")
            doc = {
                "format": "tidradio-h3-config",
                "version": 1,
                "app": "Radio-Active",
                "description": "Complete TD-H3 configuration: channels, all settings, VFOs and FM presets, plus the full 8192-byte EEPROM image.",
                "saved_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "radio": canonical["radio"],
                "image": {
                    "encoding": "base64",
                    "length": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "data": base64.b64encode(raw).decode("ascii"),
                },
                "state": saved_state,
            }
            return {"document": doc, "filename": f"h3-radio-config-{variant}-{stamp}.json"}

    def load_config(self, doc: dict, filename: str | None = None) -> dict:
        """Load a complete configuration file into the draft.  Does not write."""
        if isinstance(doc, dict) and doc.get("format") == "radio-active-config":
            return self._load_chirp_config(doc, filename)
        if not isinstance(doc, dict) or doc.get("format") != "tidradio-h3-config":
            if isinstance(doc, dict) and doc.get("format") == layout.LAYOUT_FORMAT:
                raise ApiError(
                    "This is a channel layout file, not a complete radio configuration. Use Load Channel Layout instead.",
                    400, "wrong_file_type",
                )
            raise ApiError("This is not a saved Radio-Active configuration file.", 400, "bad_file")
        try:
            version = int(doc.get("version", 0))
        except (TypeError, ValueError):
            version = 0
        if version != 1:
            raise ApiError(f"Unsupported configuration file version ({doc.get('version')!r}).", 400, "bad_file")
        image = doc.get("image")
        if not isinstance(image, dict) or image.get("encoding") != "base64" or not image.get("data"):
            raise ApiError("The configuration file has no EEPROM image.", 400, "bad_file")
        try:
            raw = base64.b64decode(str(image.get("data")), validate=True)
        except Exception as exc:
            raise ApiError("The configuration file image is not valid base64 data.", 400, "bad_file") from exc
        if len(raw) != h3.MEMSIZE:
            raise ApiError(f"The configuration image is {len(raw)} bytes; it must be {h3.MEMSIZE} bytes.", 400, "bad_file")
        expected_hash = str(image.get("sha256") or "").lower()
        actual_hash = hashlib.sha256(raw).hexdigest()
        if expected_hash and expected_hash != actual_hash:
            raise ApiError("The configuration file is damaged: its checksum does not match.", 400, "bad_file")
        radio_meta = doc.get("radio") if isinstance(doc.get("radio"), dict) else {}
        ident_hex = str(radio_meta.get("ident_hex") or "")
        try:
            ident = bytes.fromhex(ident_hex)
        except ValueError as exc:
            raise ApiError("The configuration file has no valid radio identification.", 400, "bad_file") from exc
        model = h3.MODELS.get(ident)
        if model is None:
            raise ApiError(
                "This configuration was saved for an unsupported radio type. Supported: TIDRADIO TD-H3 Unlocked, GMRS and HAM (stock firmware).",
                400, "unsupported_radio",
            )

        with self.lock:
            target = self.detected
            compatible: bool | None = None
            port = "(loaded from file)"
            label = f"{model['name']} {model['variant']}"
            extra_warnings: list[str] = []
            if target:
                target_ident_hex = str(target.get("ident_hex") or "")
                if target_ident_hex == ident.hex():
                    compatible = True
                    port = target.get("port") or port
                else:
                    compatible = False
                    target_label = f"{target.get('model', 'radio')} {target.get('variant', '')}".strip()
                    extra_warnings.append(
                        f"This file is for {label}, but the detected radio is {target_label}. Writing is blocked for safety."
                    )
            state = h3.decode_state(raw, model, port, ident)
            active = sum(1 for c in state["channels"] if not c.get("empty"))
            fm_filled = sum(1 for p in state["fm"]["presets"] if p is not None)
            if compatible is True:
                msg = (
                    f"Loaded complete configuration for {label}: {active} active channels, 80 settings and "
                    f"{fm_filled} FM presets. The connected radio matches. Click Write & Verify to send it."
                )
            elif compatible is False:
                msg = (
                    f"Loaded complete configuration for {label}: {active} active channels. "
                    "The detected radio does not match, so writing is blocked."
                )
            else:
                msg = (
                    f"Loaded complete configuration for {label}: {active} active channels, 80 settings and "
                    f"{fm_filled} FM presets. No matching radio is detected yet; connect it and click Write & Verify."
                )
            state["message"] = msg
            self.raw = raw
            self.model = model
            self.ident = ident
            self.state = state
            self.radio = None
            self.port = port if compatible else None
            self.source = "config"
            self.loaded_name = filename or str(doc.get("saved_at") or "configuration")
            self.last_read_at = None
            return {
                "state": state,
                "compatible": compatible,
                "message": msg,
                "warnings": extra_warnings + list(state.get("warnings") or []),
                "label": label,
                "filename": self.loaded_name,
            }

    def export_layout(self, incoming: dict | None = None) -> dict:
        """Build a portable channel-only layout file."""
        state = incoming if isinstance(incoming, dict) and "channels" in incoming else self.state
        if not state or not isinstance(state.get("channels"), list):
            raise ApiError("No channels are loaded to save.", 409, "not_loaded")
        channels = layout.active_channels(state["channels"])
        radio_meta = state.get("radio") if isinstance(state.get("radio"), dict) else {}
        source_radio = {
            key: radio_meta.get(key) for key in ("model", "variant", "key", "ident_hex", "channels", "firmware")
            if radio_meta.get(key) is not None
        }
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
        doc = {
            "format": layout.LAYOUT_FORMAT,
            "version": layout.LAYOUT_VERSION,
            "app": "Radio-Active",
            "description": "Portable channel layout. It holds channels only, not radio settings. Import converts channels to fit the detected radio.",
            "saved_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "source_radio": source_radio,
            "channel_count": len(channels),
            "channels": channels,
        }
        return {"document": doc, "filename": f"h3-channel-layout-{len(channels)}ch-{stamp}.json"}

    def load_layout(self, doc: dict, filename: str | None = None) -> dict:
        """Read the target radio, convert the portable layout to it, and make a draft."""
        if not isinstance(doc, dict) or doc.get("format") != layout.LAYOUT_FORMAT:
            if isinstance(doc, dict) and doc.get("format") == "tidradio-h3-config":
                raise ApiError(
                    "This is a complete radio configuration, not a channel layout. Use Load Radio Configuration instead.",
                    400, "wrong_file_type",
                )
            raise ApiError("This is not a saved H3 channel layout file.", 400, "bad_file")
        try:
            version = int(doc.get("version", 0))
        except (TypeError, ValueError):
            version = 0
        if version != layout.LAYOUT_VERSION:
            raise ApiError(f"Unsupported channel layout version ({doc.get('version')!r}).", 400, "bad_file")
        source_channels = doc.get("channels")
        if not isinstance(source_channels, list):
            raise ApiError("The channel layout file has no channel list.", 400, "bad_file")
        if not any(isinstance(c, dict) and not c.get("empty") for c in source_channels):
            raise ApiError("The channel layout file contains no active channels.", 400, "bad_file")

        with self.lock:
            if self.demo:
                radio, raw, model, port, ident = self._read_demo()
            else:
                preferred = self.port or (self.detected or {}).get("port")
                radio, raw, model, port, ident = self._read_real(preferred)
            if model.get("driver") == "chirp":
                target = chirp_bridge.decode_state(raw, model, port, ident)
            else:
                target = h3.decode_state(raw, model, port, ident)
            converted, report = layout.convert_channels(source_channels, target, model)
            new_state = dict(target)
            new_state["channels"] = converted
            imported = report["imported"]
            skipped = len(report["skipped"])
            beyond = len(report["beyond_limit"])
            changed = len(report["changed"])
            label = f"{model['name']} {model['variant']}"
            msg = (
                f"Converted {report['source_active']} layout channels for {label}: {imported} placed, "
                f"{skipped} skipped, {beyond} beyond the slot limit, {changed} adapted. "
                "The radio's settings, VFOs and FM presets were kept. Click Write & Verify to send the channels."
            )
            new_state["message"] = msg
            self.radio = radio
            self.raw = raw
            self.model = model
            self.ident = ident
            self.port = port
            self.state = new_state
            self.source = "layout"
            self.loaded_name = filename or str(doc.get("saved_at") or "channel layout")
            self.last_read_at = time.time()
            self.detected = target["radio"]
            warnings: list[str] = []
            for item in report["skipped"][:6]:
                warnings.append(f"Slot {item['source_slot']} {item['name'] or '(no name)'}: {item['reason']}.")
            if skipped > 6:
                warnings.append(f"...and {skipped - 6} more skipped channels.")
            if beyond:
                warnings.append(f"{beyond} channel(s) did not fit in {model['channels']} slots and were dropped.")
            return {"state": new_state, "report": report, "message": msg, "warnings": warnings, "label": label}

    def status(self) -> dict:
        with self.lock:
            return {
                "app_version": APP_VERSION,
                "demo": self.demo,
                "connected": self.state is not None,
                "detected": self.detected,
                "source": self.source,
                "loaded_name": self.loaded_name,
                "port": self.port,
                "ports": port_summaries(),
                "candidates": candidate_ports(),
                "last_read_at": self.last_read_at,
                "radio": self.state["radio"] if self.state else None,
                "message": self.state.get("message") if self.state else None,
            }

    def libraries(self) -> dict:
        return frequencies.libraries()

    def models_info(self) -> dict:
        with self.lock:
            catalog = models.refresh_h3_models()
            return models.models_info(catalog)

    def model_template(self) -> dict:
        with self.lock:
            probe = self.last_probe or {}
            return models.template_response(port_summaries(), probe.get("attempts", []))

    def import_model(self, doc: dict, filename: str | None = None) -> dict:
        with self.lock:
            result = models.save_model_file(doc, filename)
            info = models.models_info(result["catalog"])
            loaded = result["entry"][0] if result["entry"] else {}
            label = f"{loaded.get('name', 'radio')} {loaded.get('variant', '')}".strip()
            if loaded.get("status") == "reference":
                message = (
                    f"Loaded reference model file {result['filename']} for {label}. "
                    "It is listed offline, but read and write need a protocol driver for this radio family."
                )
            else:
                message = (
                    f"Loaded local model file {result['filename']} for {label}. "
                    "Detection checks local models first and stays offline."
                )
            return {
                "message": message,
                "file": result["filename"],
                "model": loaded,
                **info,
            }

    def fm_local(self, zip_code: str, slot_count: int) -> dict:
        slot_count = max(1, min(int(slot_count or 25), 25))
        if slot_count == 1:
            return {
                "single_slot": True,
                "slot_count": 1,
                "presets": [104.7],
                "labels": [{"freq_mhz": 104.7, "call": "Q105", "name": "Q105", "city": "", "state": "",
                            "distance_mi": None, "note": "Single FM slot fallback: 104.7 MHz Q105"}],
                "source": "single-slot fallback",
                "message": "This radio has one FM preset slot. It was set to 104.7 MHz Q105.",
            }
        result = stations.local_fm_stations(zip_code, limit=slot_count)
        stations_list = result["stations"]
        presets = [s["freq_mhz"] for s in stations_list] + [None] * (slot_count - len(stations_list))
        labels = [{"freq_mhz": s["freq_mhz"], "call": s["call"], "name": s["call"], "city": s["city"],
                   "state": s["state"], "distance_mi": s["distance_mi"], "note": s["licensee"]}
                  for s in stations_list]
        labels += [None] * (slot_count - len(labels))
        loc = result["location"]
        return {
            "single_slot": False,
            "slot_count": slot_count,
            "presets": presets,
            "labels": labels,
            "location": loc,
            "source": result["source"],
            "radius_km": result.get("radius_km"),
            "message": (
                f"Found {len(stations_list)} local FM stations near {loc['place']}, {loc['state']} "
                f"({loc['zip']}) from {result['source']} and filled {len(stations_list)} of {slot_count} preset slots. "
                "Click Write to Radio to save them."
            ),
        }


# ---------------------------------------------------------------------------
# Flask application
# ---------------------------------------------------------------------------


def create_app(demo: bool = False) -> Flask:
    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
    manager = RadioManager(demo=demo)
    app.config["MANAGER"] = manager

    @app.after_request
    def no_store(resp):
        # The browser must always get the current UI files, never a stale tab fix.
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/")
    def index():
        return send_from_directory(STATIC_DIR, "index.html")

    @app.get("/favicon.ico")
    def favicon():
        return ("", 204)

    @app.get("/api/status")
    def api_status():
        return jsonify(manager.status())

    @app.post("/api/cancel")
    def api_cancel():
        return jsonify(manager.cancel())

    @app.post("/api/detect")
    def api_detect():
        payload = request.get_json(silent=True) or {}
        model_id = payload.get("model_id") if isinstance(payload, dict) else None
        model_id = str(model_id).strip() if model_id else None
        return jsonify(manager.detect(selected_model_id=model_id))

    @app.post("/api/config/save")
    def api_config_save():
        payload = request.get_json(silent=True) or {}
        return jsonify(manager.export_config(payload.get("state")))

    @app.post("/api/config/load")
    def api_config_load():
        payload = request.get_json(silent=True) or {}
        doc = payload.get("document")
        if isinstance(doc, str):
            try:
                doc = json.loads(doc)
            except json.JSONDecodeError as exc:
                raise ApiError("The configuration file is not valid JSON.", 400, "bad_file") from exc
        return jsonify(manager.load_config(doc, str(payload.get("filename") or "") or None))

    @app.post("/api/layout/save")
    def api_layout_save():
        payload = request.get_json(silent=True) or {}
        return jsonify(manager.export_layout(payload.get("state")))

    @app.post("/api/layout/load")
    def api_layout_load():
        payload = request.get_json(silent=True) or {}
        doc = payload.get("document")
        if isinstance(doc, str):
            try:
                doc = json.loads(doc)
            except json.JSONDecodeError as exc:
                raise ApiError("The channel layout file is not valid JSON.", 400, "bad_file") from exc
        return jsonify(manager.load_layout(doc, str(payload.get("filename") or "") or None))

    @app.get("/api/libraries")
    def api_libraries():
        return jsonify(manager.libraries())

    @app.get("/api/models")
    def api_models():
        return jsonify(manager.models_info())

    @app.post("/api/models/template")
    def api_model_template():
        return jsonify(manager.model_template())

    @app.post("/api/models/import")
    def api_model_import():
        payload = request.get_json(silent=True) or {}
        doc = payload.get("document")
        if isinstance(doc, str):
            try:
                doc = json.loads(doc)
            except json.JSONDecodeError as exc:
                raise ApiError("The model file is not valid JSON.", 400, "bad_model") from exc
        try:
            return jsonify(manager.import_model(doc, str(payload.get("filename") or "") or None))
        except models.ModelError as exc:
            raise ApiError(str(exc), 400, "bad_model") from exc

    @app.post("/api/read")
    def api_read():
        return jsonify(manager.read())

    @app.post("/api/write")
    def api_write():
        payload = request.get_json(silent=True) or {}
        state = payload.get("state", payload)
        if not isinstance(state, dict) or "channels" not in state:
            raise ApiError("The request does not contain a radio configuration.", 400, "bad_request")
        return jsonify(manager.write(state))

    @app.post("/api/fm/local")
    def api_fm_local():
        payload = request.get_json(silent=True) or {}
        slot_count = payload.get("slot_count", 25)
        try:
            slot_count = int(slot_count)
        except (TypeError, ValueError):
            slot_count = 25
        try:
            return jsonify(manager.fm_local(str(payload.get("zip", "")), slot_count))
        except stations.LookupError_ as exc:
            raise ApiError(str(exc), 400, "fm_lookup") from exc

    @app.post("/api/air/local")
    def api_air_local():
        payload = request.get_json(silent=True) or {}
        try:
            result = stations.local_air(str(payload.get("zip", "")), max_airports=4)
        except stations.LookupError_ as exc:
            raise ApiError(str(exc), 400, "air_lookup") from exc
        except Exception as exc:
            raise ApiError(str(exc), 500, "air_lookup") from exc
        loc = result["location"]
        result["message"] = (
            f"Found {len(result['channels'])} airband frequencies at {len(result['airports'])} airports "
            f"near {loc['place']}, {loc['state']} ({loc['zip']})."
        )
        return jsonify(result)

    @app.errorhandler(ApiError)
    def handle_api_error(exc: ApiError):
        return jsonify({"error": exc.message, "code": exc.code}), exc.status

    @app.errorhandler(404)
    def handle_404(_exc):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Unknown API endpoint.", "code": "not_found"}), 404
        return send_from_directory(STATIC_DIR, "index.html")

    @app.errorhandler(Exception)
    def handle_unexpected(exc: Exception):
        LOG.exception("Unhandled error")
        if request.path.startswith("/api/"):
            return jsonify({"error": f"Unexpected server error: {exc}", "code": "server_error"}), 500
        return "Unexpected server error", 500

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Radio-Active: Linux workbench for programmable radios")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--demo", action="store_true", help="Use a simulated TD-H3 instead of serial hardware")
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser window")
    args = parser.parse_args()

    app = create_app(demo=args.demo)
    url = f"http://{args.host}:{args.port}/"
    print(f"Radio-Active running at {url}" + ("  [DEMO MODE]" if args.demo else ""))
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    app.run(host=args.host, port=args.port, threaded=True, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
