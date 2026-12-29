"""Offline local radio model catalog and templates.

Detection never uses the internet.  Every detection re-reads ``models/*.json``
from disk and registers entries that use a built-in driver.  The TIDRADIO
TD-H3 models shipped in ``models/`` are local copies of the built-in fallback
definitions in ``h3.py``; a local file with the same radio identification
overrides the built-in entry.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import os
import pathlib
import re

import chirp_bridge
import h3

ROOT = pathlib.Path(__file__).resolve().parent
MODEL_FORMAT = "radio-active-model"
TEMPLATE_FORMAT = "radio-active-model-template"
MODEL_VERSION = 1

# Built-in protocol drivers.  A new radio family needs a driver here before
# its model file can read or write memory.
SUPPORTED_DRIVERS = {
    "td-h3": "TIDRADIO TD-H3 stock clone protocol (38400 8N1, 32-byte blocks)",
    "chirp": "CHIRP clone driver installed on this computer (probe, read and write)",
}
TD_H3_PROFILES = {"h3": "Unlocked", "h3-gmrs": "GMRS", "h3-ham": "HAM"}

# Capture the original built-ins before local files are applied.
BUILTIN_H3_MODELS = copy.deepcopy(h3.MODELS)

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")
_USB_RE = re.compile(r"^[0-9a-f]{4}$")


class ModelError(ValueError):
    """A local model file or template is not valid."""


def models_dir() -> pathlib.Path:
    override = os.environ.get("RADIO_ACTIVE_MODELS_DIR")
    if override:
        return pathlib.Path(override).expanduser()
    return ROOT / "models"


def bundled_models_dir() -> pathlib.Path | None:
    """Read-only bundled model folder, when the app keeps it separate."""
    override = os.environ.get("RADIO_ACTIVE_BUNDLED_MODELS_DIR")
    if not override:
        return None
    directory = pathlib.Path(override).expanduser()
    if directory == models_dir():
        return None
    return directory


def _display_dir(directory: pathlib.Path) -> str:
    try:
        return str(directory.resolve().relative_to(ROOT.resolve())) + "/"
    except ValueError:
        return str(directory)


def _hex_ident(value) -> bytes:
    text = str(value or "").strip().lower().replace(" ", "").replace(":", "")
    if text.startswith("0x"):
        text = text[2:]
    try:
        data = bytes.fromhex(text)
    except ValueError as exc:
        raise ModelError("match.ident_hex must be hexadecimal bytes") from exc
    if len(data) != 8:
        raise ModelError(
            f"match.ident_hex must be 8 bytes (16 hex characters), got {len(data)} byte(s)"
        )
    return data


def _usb_id(value) -> str | None:
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    if not _USB_RE.fullmatch(text):
        raise ModelError(f"USB ID {value!r} must be 4 hex characters, for example '1a86'")
    return text


def _normalize(doc, filename: str) -> dict:
    if not isinstance(doc, dict):
        raise ModelError("The model file must contain a JSON object.")
    fmt = doc.get("format")
    if fmt == TEMPLATE_FORMAT:
        raise ModelError(
            "This is a model template. Change \"format\" to \"radio-active-model\", "
            "fill in a unique id, name and match.ident_hex, then load it again."
        )
    if fmt != MODEL_FORMAT:
        raise ModelError(
            f"Not a Radio-Active model file: format must be \"{MODEL_FORMAT}\"."
        )
    try:
        version = int(doc.get("version", 0))
    except (TypeError, ValueError):
        version = 0
    if version != MODEL_VERSION:
        raise ModelError(f"Unsupported model file version ({doc.get('version')!r}).")

    driver = str(doc.get("driver") or "").strip()
    if driver not in SUPPORTED_DRIVERS and driver != "reference":
        installed = ", ".join(SUPPORTED_DRIVERS)
        raise ModelError(
            f"Driver {driver!r} is not installed in this app. Installed driver(s): {installed}. "
            "For a reference-only entry with no driver yet, use driver 'reference' and status 'reference'."
        )

    model_id = str(doc.get("id") or "").strip().lower()
    if not _ID_RE.fullmatch(model_id):
        raise ModelError("id must be 2-64 lowercase letters, digits, dot, dash or underscore.")
    name = str(doc.get("name") or "").strip()
    if not name:
        raise ModelError("name is required.")
    variant = str(doc.get("variant") or "").strip()
    brand = str(doc.get("brand") or "").strip()
    protocol_notes = str(doc.get("protocol_notes") or "").strip()

    match = doc.get("match") if isinstance(doc.get("match"), dict) else {}
    usb_vid = _usb_id(match.get("usb_vid"))
    usb_pid = _usb_id(match.get("usb_pid"))

    if driver == "chirp":
        chirp_driver = str(doc.get("chirp_driver") or "").strip()
        if not chirp_driver:
            raise ModelError("chirp_driver is required when driver is 'chirp'.")
        if not chirp_bridge.is_available():
            raise ModelError(
                "CHIRP is not installed on this computer. Install the 'chirp' package "
                "to use the CHIRP protocol drivers."
            )
        try:
            info = chirp_bridge.feature_info(chirp_driver)
        except Exception as exc:
            raise ModelError(f"CHIRP driver {chirp_driver!r} is not available: {exc}") from exc
        runtime = {
            "key": chirp_driver,
            "name": name,
            "variant": variant,
            "channels": info["channels"],
            "name_length": info["name_length"],
            "modes": info["modes"],
            "fm_presets": 0,
            "power_levels": info["power_levels"],
            "power_watts": {},
            "rx_ranges": info["rx_ranges"],
            "tx_ranges": info["tx_ranges"],
            "driver": "chirp",
            "chirp_driver": chirp_driver,
            "model_id": model_id,
            "model_file": filename,
            "ident_hex": chirp_bridge.pseudo_ident(chirp_driver).hex(),
        }
        return {
            "id": model_id,
            "brand": brand,
            "name": name,
            "variant": variant,
            "driver": "chirp",
            "key": chirp_driver,
            "ident": None,
            "ident_hex": "",
            "usb_vid": usb_vid,
            "usb_pid": usb_pid,
            "file": filename,
            "notes": str(doc.get("notes") or ""),
            "protocol_notes": protocol_notes,
            "driver_status": "integrated",
            "driver_sources": [],
            "driver_note": "",
            "memory": None,
            "status": "ready",
            "supported": True,
            "runtime": runtime,
        }

    if driver == "reference":
        memory = doc.get("memory") if isinstance(doc.get("memory"), dict) else None
        return {
            "id": model_id,
            "brand": brand,
            "name": name,
            "variant": variant,
            "driver": "reference",
            "key": None,
            "ident": None,
            "ident_hex": "",
            "usb_vid": usb_vid,
            "usb_pid": usb_pid,
            "file": filename,
            "notes": str(doc.get("notes") or ""),
            "protocol_notes": protocol_notes,
            "driver_status": str(doc.get("driver_status") or "").strip(),
            "driver_sources": doc.get("driver_sources") if isinstance(doc.get("driver_sources"), list) else [],
            "driver_note": str(doc.get("driver_note") or "").strip(),
            "memory": memory,
            "status": "reference",
            "supported": False,
            "runtime": None,
        }

    ident = _hex_ident(match.get("ident_hex"))

    key = str(doc.get("key") or "h3").strip()
    if key not in TD_H3_PROFILES:
        raise ModelError(
            "key must be 'h3', 'h3-gmrs' or 'h3-ham' when driver is 'td-h3'."
        )

    memory = doc.get("memory") if isinstance(doc.get("memory"), dict) else {}

    def int_field(field: str, low: int, high: int) -> int:
        if field not in memory:
            raise ModelError(f"memory.{field} is required.")
        try:
            value = int(memory[field])
        except (TypeError, ValueError) as exc:
            raise ModelError(f"memory.{field} must be a number.") from exc
        if not low <= value <= high:
            raise ModelError(f"memory.{field} must be between {low} and {high} for driver 'td-h3'.")
        return value

    channels = int_field("channels", 1, 199)
    name_length = int_field("name_length", 1, 8)
    fm_presets = int_field("fm_presets", 0, 25)

    modes = memory.get("modes")
    if not isinstance(modes, list) or not modes:
        raise ModelError("memory.modes must be a non-empty list, for example [\"FM\", \"NFM\", \"AM\"].")
    clean_modes: list[str] = []
    for mode in modes:
        text = str(mode).strip().upper()
        if text not in ("FM", "NFM", "AM"):
            raise ModelError("memory.modes may only contain FM, NFM and AM.")
        if text not in clean_modes:
            clean_modes.append(text)

    power_levels = memory.get("power_levels")
    if not isinstance(power_levels, list) or not power_levels:
        raise ModelError("memory.power_levels must be a non-empty list, for example [\"Low\", \"High\"].")
    clean_power: list[str] = []
    for level in power_levels:
        text = str(level).strip()
        if not text:
            raise ModelError("memory.power_levels cannot contain an empty name.")
        if text not in clean_power:
            clean_power.append(text)
    if len(clean_power) > 2:
        raise ModelError("memory.power_levels can contain at most 2 levels with driver 'td-h3'.")

    power_watts = memory.get("power_watts")
    if power_watts is None:
        power_watts = {}
    if not isinstance(power_watts, dict):
        raise ModelError("memory.power_watts must be an object like {\"Low\": 2.0, \"High\": 5.0}.")

    runtime = {
        "key": key,
        "name": name,
        "variant": variant,
        "channels": channels,
        "name_length": name_length,
        "modes": clean_modes,
        "fm_presets": fm_presets,
        "power_levels": clean_power,
        "power_watts": {str(k): v for k, v in power_watts.items()},
        "gmrs": key == "h3-gmrs" or bool(memory.get("gmrs", False)),
        "ham": key == "h3-ham" or bool(memory.get("ham", False)),
        "tx220": bool(memory.get("tx220", False)),
        "default_tx220": bool(memory.get("default_tx220", False)),
        "driver": driver,
        "model_id": model_id,
        "model_file": filename,
        "ident_hex": ident.hex(),
    }
    return {
        "id": model_id,
        "brand": brand,
        "name": name,
        "variant": variant,
        "driver": driver,
        "key": key,
        "ident": ident,
        "ident_hex": ident.hex(),
        "usb_vid": usb_vid,
        "usb_pid": usb_pid,
        "file": filename,
        "notes": str(doc.get("notes") or ""),
        "protocol_notes": protocol_notes,
        "driver_status": "integrated",
        "driver_sources": [],
        "driver_note": "",
        "memory": None,
        "status": "ready",
        "supported": True,
        "runtime": runtime,
    }


def _load_model_file(path: pathlib.Path, problems: list[str]) -> dict | None:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        problems.append(f"{path.name}: could not read file ({exc})")
        return None
    except json.JSONDecodeError as exc:
        problems.append(f"{path.name}: not valid JSON ({exc.msg})")
        return None
    if isinstance(doc, dict) and doc.get("format") == TEMPLATE_FORMAT:
        return None
    if isinstance(doc, dict) and doc.get("driver") == "chirp":
        if os.environ.get("RADIO_ACTIVE_SKIP_CHIRP") == "1" or not chirp_bridge.is_available():
            # No CHIRP package on this system; hide those entries cleanly.
            return None
        chirp_driver = str(doc.get("chirp_driver") or "").strip()
        if chirp_bridge.using_bundled() and chirp_driver not in chirp_bridge.driver_names():
            # The APK bundles only the AnyTone driver; hide other CHIRP models.
            return None
    try:
        return _normalize(doc, path.name)
    except ModelError as exc:
        problems.append(f"{path.name}: {exc}")
        return None


def _load_model_dir(directory: pathlib.Path, problems: list[str]) -> list[dict]:
    entries: list[dict] = []
    if not directory.exists():
        return entries
    for path in sorted(directory.glob("*.json")):
        entry = _load_model_file(path, problems)
        if entry is not None:
            entries.append(entry)
    return entries


def load_catalog() -> dict:
    """Read local models from disk.  This is local-only and offline.

    On Android the app ships bundled models in a separate read-only folder.
    Imported models live in ``models_dir()`` and override a bundled file with
    the same file name, id, or radio identification.
    """
    directory = models_dir()
    problems: list[str] = []
    entries = _load_model_dir(directory, problems)
    bundled = bundled_models_dir()
    if bundled is not None:
        user_files = {entry["file"] for entry in entries}
        user_ids = {entry["id"] for entry in entries}
        user_idents = {entry["ident"] for entry in entries if entry.get("ident") is not None}
        bundled_entries = []
        for entry in _load_model_dir(bundled, problems):
            if entry["file"] in user_files or entry["id"] in user_ids:
                continue
            if entry.get("ident") is not None and entry["ident"] in user_idents:
                continue
            bundled_entries.append(entry)
        entries = bundled_entries + entries
    return {
        "directory": directory,
        "display_dir": _display_dir(directory),
        "entries": entries,
        "problems": problems,
        "files": [entry["file"] for entry in entries],
    }


def refresh_h3_models(catalog: dict | None = None) -> dict:
    """Load local models and register td-h3 driver entries for this detection."""
    catalog = catalog or load_catalog()
    h3.MODELS.clear()
    h3.MODELS.update(copy.deepcopy(BUILTIN_H3_MODELS))
    for entry in catalog["entries"]:
        if entry.get("supported") and entry.get("ident") is not None and entry["driver"] == "td-h3":
            h3.MODELS[entry["ident"]] = copy.deepcopy(entry["runtime"])
    return catalog


def summary(catalog: dict | None = None) -> list[dict]:
    catalog = catalog or load_catalog()
    return [
        {
            "id": entry["id"],
            "brand": entry.get("brand", ""),
            "name": entry["name"],
            "variant": entry["variant"],
            "driver": entry["driver"],
            "key": entry["key"],
            "ident_hex": entry["ident_hex"],
            "usb_vid": entry["usb_vid"],
            "usb_pid": entry["usb_pid"],
            "file": entry["file"],
            "status": entry.get("status", "ready"),
            "supported": bool(entry.get("supported", True)),
            "protocol_notes": entry.get("protocol_notes", ""),
            "driver_status": entry.get("driver_status", ""),
            "driver_sources": entry.get("driver_sources", []),
            "driver_note": entry.get("driver_note", ""),
        }
        for entry in catalog["entries"]
    ]


def models_info(catalog: dict | None = None) -> dict:
    catalog = catalog or load_catalog()
    entries = catalog["entries"]
    ready = sum(1 for entry in entries if entry.get("supported"))
    result = {
        "offline": True,
        "directory": catalog["display_dir"],
        "models": summary(catalog),
        "count": len(entries),
        "ready_count": ready,
        "reference_count": len(entries) - ready,
        "problems": catalog["problems"],
        "drivers": SUPPORTED_DRIVERS,
        "template_file": "TEMPLATE.json",
    }
    return result


def save_model_file(doc, filename: str | None = None) -> dict:
    """Validate and save a local model file into ``models/`` (offline)."""
    entry = _normalize(doc, filename or "model.json")
    directory = models_dir()
    directory.mkdir(parents=True, exist_ok=True)
    # One model per file.  The file name comes from the validated model id.
    target = directory / f"{entry['id']}.json"
    existing = load_catalog()
    if entry.get("ident") is not None:
        for other in existing["entries"]:
            if (
                other.get("ident") == entry["ident"]
                and other["file"] != target.name
                and (directory / other["file"]).exists()
            ):
                raise ModelError(
                    f"Local model file {other['file']} already uses identification "
                    f"{entry['ident_hex']}. Remove or update that file first."
                )
    # Save a clean copy; the local file is the source of truth from now on.
    clean = dict(doc)
    clean["format"] = MODEL_FORMAT
    clean["version"] = MODEL_VERSION
    clean["id"] = entry["id"]
    target.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    catalog = refresh_h3_models(load_catalog())
    return {"filename": target.name, "entry": summary({"entries": [entry]}), "catalog": catalog}


def template_document(ports: list[dict] | None = None, attempts: list[dict] | None = None) -> dict:
    """Return an editable local model template with observed USB details."""
    ports = ports or []
    attempts = attempts or []
    first = ports[0] if ports else {}
    observed = {
        "device": first.get("device", ""),
        "vid": first.get("vid"),
        "pid": first.get("pid"),
        "description": first.get("description", ""),
        "manufacturer": first.get("manufacturer", ""),
        "product": first.get("product", ""),
        "hwid": first.get("hwid", ""),
    } if first else None
    return {
        "format": TEMPLATE_FORMAT,
        "version": MODEL_VERSION,
        "_instructions": [
            "Radio-Active detection is offline. It checks the local models/ folder first on every detection.",
            "To turn this template into a model file: change format to 'radio-active-model', set a unique id, name and variant, and fill match.ident_hex with the radio's 8-byte identification (16 hex characters).",
            "driver can be 'td-h3' (built-in TD-H3 driver), 'chirp' (a clone driver from the installed CHIRP package), or 'reference' (listing only, no read/write).",
            "For the chirp driver, set chirp_driver to the CHIRP driver name, for example 'Baofeng_UV-5R'. key and match.ident_hex are not needed for chirp models.",
            "For a listing without a driver yet, set status to 'reference' and driver to 'reference'. Reference files are shown in the local model list but cannot be read or written.",
            "key must be 'h3', 'h3-gmrs' or 'h3-ham' with the td-h3 driver.",
            "match.usb_vid and match.usb_pid are hints only. They do not identify a radio by themselves.",
            "Load the finished file from the splash screen with Load Model File, or copy it into models/ and click Detect Again. No internet is used.",
        ],
        "id": "my-radio-model",
        "name": "New Radio",
        "variant": "Variant",
        "driver": "td-h3",
        "key": "h3",
        "match": {
            "ident_hex": "",
            "usb_vid": first.get("vid") or "",
            "usb_pid": first.get("pid") or "",
        },
        "memory": {
            "channels": 199,
            "name_length": 8,
            "modes": ["FM", "NFM", "AM"],
            "fm_presets": 25,
            "power_levels": ["Low", "High"],
            "power_watts": {"Low": 2.0, "High": 5.0},
            "tx220": False,
        },
        "notes": "",
        "observed_device": observed,
        "observed_attempts": attempts,
    }


def template_response(ports: list[dict] | None = None, attempts: list[dict] | None = None) -> dict:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    return {
        "filename": f"radio-model-template-{stamp}.json",
        "document": template_document(ports, attempts),
    }
