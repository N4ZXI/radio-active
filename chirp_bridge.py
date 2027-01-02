"""CHIRP driver bridge for Radio-Active.

The app uses the CHIRP package installed on this Linux system as a real
protocol driver engine.  CHIRP ships clone-mode drivers for many analog
radios.  This module identifies a radio, downloads and uploads its memory
image, and converts CHIRP memory/settings to and from the Radio-Active state
format.  No internet access is used.
"""

from __future__ import annotations

import errno
import hashlib
import logging
import os
import re
import sys

import serial

import android_serial

LOG = logging.getLogger(__name__)

CHIRP_PATHS = (
    "/usr/lib/python3/dist-packages",
    "/usr/local/lib/python3/dist-packages",
)
# Bundled copy of the CHIRP core and the AnyTone AT-778UV/AT-778UVII driver.
# Android has no system CHIRP package, so the app ships these files in the APK.
BUNDLED_CHIRP_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "vendor"
)
_CONST = None
_DIRECTORY = None
_CHIRP_FILE = ""


class ChirpError(Exception):
    """Base error for the CHIRP bridge."""


class ChirpNotAvailable(ChirpError):
    """The CHIRP package or the requested driver is not installed."""


class ChirpPermissionError(ChirpError):
    """The serial port is not readable/writable by this user."""


class ChirpValidationError(ChirpError):
    """The edited configuration cannot be encoded by the CHIRP driver."""


class ChirpModelMismatch(ChirpError):
    """The connected radio is a different model than the selected one."""

    def __init__(self, message: str, actual: str = "", expected: str = ""):
        super().__init__(message)
        self.actual = actual
        self.expected = expected


class ChirpNoResponse(ChirpError):
    """The radio did not answer the CHIRP driver handshake."""


class ChirpCancelled(ChirpError):
    """The user cancelled the current radio operation."""


def _bundled_chirp_path() -> str:
    """Folder that holds the bundled ``chirp`` package on real disk."""
    override = os.environ.get("RADIO_ACTIVE_BUNDLED_CHIRP_DIR")
    if override and os.path.isdir(os.path.join(override, "chirp")):
        return os.path.abspath(override)
    return os.path.abspath(BUNDLED_CHIRP_PATH)


def _load() -> None:
    global _CONST, _DIRECTORY, _CHIRP_FILE
    if _DIRECTORY is not None:
        return
    for path in CHIRP_PATHS:
        if os.path.isdir(path) and path not in sys.path:
            sys.path.append(path)
    bundled_path = _bundled_chirp_path()
    try:
        from chirp import chirp_common, directory, errors, memmap, settings  # noqa: F401
    except Exception:
        # No system CHIRP package (Android). Use the bundled copy in vendor/.
        if os.path.isdir(bundled_path) and bundled_path not in sys.path:
            sys.path.insert(0, bundled_path)
        try:
            from chirp import chirp_common, directory, errors, memmap, settings  # noqa: F401
        except Exception as exc:  # pragma: no cover - depends on bundled files
            raise ChirpNotAvailable(
                "CHIRP is not installed on this computer and the bundled CHIRP "
                f"driver files are missing ({exc})."
            ) from exc
    try:
        import chirp as _chirp
        _CHIRP_FILE = os.path.abspath(_chirp.__file__)
    except Exception:
        _CHIRP_FILE = ""
    bundled = bool(_CHIRP_FILE) and _CHIRP_FILE.startswith(bundled_path + os.sep)
    try:
        directory.import_drivers()
    except Exception as exc:  # pragma: no cover - depends on driver files
        raise ChirpNotAvailable(f"CHIRP drivers could not be loaded ({exc}).") from exc
    if bundled:
        # In the Android APK the Python files are compiled and zipped, so the
        # glob inside import_drivers() cannot see them.  Import the bundled
        # drivers by module name so they register on every platform.
        for module in ("anytone778uv", "retevis_rt98"):
            try:
                __import__(f"chirp.drivers.{module}")
            except Exception as exc:  # pragma: no cover - depends on bundled files
                raise ChirpNotAvailable(
                    f"Bundled CHIRP driver {module!r} could not be loaded ({exc})."
                ) from exc
    _CONST = {
        "common": chirp_common,
        "errors": errors,
        "memmap": memmap,
        "settings": settings,
    }
    _DIRECTORY = directory


def is_available() -> bool:
    try:
        _load()
        return True
    except ChirpError:
        return False


def using_bundled() -> bool:
    """True when the bundled vendor/chirp copy is in use (Android)."""
    try:
        _load()
    except ChirpError:
        return False
    root = _bundled_chirp_path()
    return bool(_CHIRP_FILE) and _CHIRP_FILE.startswith(root + os.sep)


def driver_class(name: str):
    _load()
    cls = _DIRECTORY.DRV_TO_RADIO.get(name)
    if cls is None:
        raise ChirpNotAvailable(f"CHIRP driver {name!r} is not installed.")
    return cls


def driver_names() -> list[str]:
    _load()
    return sorted(_DIRECTORY.DRV_TO_RADIO)


def _features_template(cls):
    """Return RadioFeatures for a driver without opening a radio."""
    try:
        radio = cls(None)
        return radio.get_features(), radio.get_memsize()
    except Exception:
        size = int(getattr(cls, "_memsize", 0) or 0)
        if size:
            radio = cls(_CONST["memmap"].MemoryMapBytes(bytes(size)))
            return radio.get_features(), radio.get_memsize()
        raise


def _clean_bands(bands) -> list[list[float]]:
    out = []
    for item in bands or []:
        try:
            lo, hi = float(item[0]) / 1_000_000.0, float(item[1]) / 1_000_000.0
        except (TypeError, ValueError, IndexError):
            continue
        if hi > lo > 0:
            out.append([round(lo, 4), round(hi, 4)])
    return out


def feature_info(name: str) -> dict:
    """Static model data from a CHIRP driver (no serial port is opened)."""
    cls = driver_class(name)
    features, _size = _features_template(cls)
    bounds = features.memory_bounds or (1, 0)
    channels = max(0, int(bounds[1]) - int(bounds[0]) + 1)
    modes = [str(m).upper() for m in (features.valid_modes or []) if str(m).upper() in ("FM", "NFM", "AM")]
    if not modes:
        modes = ["FM", "NFM"]
    powers = [str(p) for p in (features.valid_power_levels or [])]
    if not powers:
        powers = ["Low", "High"]
    bands = _clean_bands(features.valid_bands)
    if not bands:
        bands = [[136.0, 174.0], [400.0, 480.0]]
    return {
        "channels": channels,
        "name_length": int(getattr(features, "valid_name_length", 0) or 8),
        "modes": modes,
        "power_levels": powers,
        "rx_ranges": bands,
        "tx_ranges": bands,
        "chirp_vendor": getattr(cls, "VENDOR", ""),
        "chirp_model": getattr(cls, "MODEL", ""),
    }


def pseudo_ident(driver_name: str) -> bytes:
    """Stable 8-byte key for a CHIRP driver (no handshake ident exists)."""
    return hashlib.sha1(driver_name.encode("utf-8")).digest()[:8]


def identity_info(port: str, model: dict, ident: bytes | None = None) -> dict:
    driver_name = model.get("chirp_driver") or model.get("key") or ""
    info = feature_info(driver_name)
    bands = info["rx_ranges"]
    rx_spans = [{"start": lo, "end": hi, "label": f"RX/TX band {lo:g}-{hi:g} MHz"} for lo, hi in bands]
    tx_spans = [{"start": lo, "end": hi, "label": f"RX/TX band {lo:g}-{hi:g} MHz"} for lo, hi in info["tx_ranges"]]
    key = pseudo_ident(driver_name) if ident is None else ident
    out = {
        "port": port,
        "baud": int(getattr(driver_class(driver_name), "BAUD_RATE", 9600) or 9600),
        "ident_hex": key.hex(),
        "model": model.get("name", ""),
        "variant": model.get("variant", ""),
        "key": driver_name,
        "chirp_driver": driver_name,
        "channels": info["channels"],
        "name_length": info["name_length"],
        "modes": info["modes"],
        "fm_presets": 0,
        "power_levels": info["power_levels"],
        "power_watts": {},
        "coverage": {
            "rx": rx_spans,
            "tx": tx_spans,
            "rx_total": {"start": min(b[0] for b in bands), "end": max(b[1] for b in bands)},
            "fm_broadcast": {
                "start": 76.0,
                "end": 108.0,
                "mode": "RX only",
                "presets": 0,
                "note": "This driver does not expose broadcast FM presets.",
            },
            "channels": info["channels"],
            "fm_presets": 0,
            "power_levels": info["power_levels"],
            "power_watts": {},
            "notes": [
                f"Protocol: installed CHIRP clone driver {driver_name}.",
                "Frequency limits come from the CHIRP driver's valid bands.",
            ],
        },
        "protocol": f"CHIRP clone driver {driver_name} (installed CHIRP)",
        "driver": "chirp",
        "firmware": "(not reported by driver)",
    }
    for field in ("model_file", "model_id"):
        if model.get(field):
            out[field] = model[field]
    return out


def _noop_status(_status) -> None:
    return None


def driver_name_for_class(cls) -> str:
    """Return the CHIRP driver name registered for *cls*, when it is known."""
    if _DIRECTORY is not None:
        try:
            name = _DIRECTORY.RADIO_TO_DRV.get(cls)
        except Exception:
            name = None
        if name:
            return str(name)
    return ""


def _driver_label(driver_name: str, cls) -> str:
    vendor = str(getattr(cls, "VENDOR", "") or "").strip()
    model = str(getattr(cls, "MODEL", "") or "").strip()
    label = f"{vendor} {model}".strip()
    return f"{label} ({driver_name})" if label else driver_name


def cancel_operation() -> None:
    android_serial.cancel_operation()


def is_cancelled() -> bool:
    return android_serial.is_cancelled()


def _is_cancel_error(exc: Exception) -> bool:
    if isinstance(exc, ChirpCancelled):
        return True
    return "cancel" in _friendly_error(exc).lower() or android_serial.is_cancelled()


def _exit_program_mode(ser, cls) -> None:
    """Ask the driver's module to leave programming mode, when it has one."""
    module = sys.modules.get(getattr(cls, "__module__", ""))
    exit_fn = getattr(module, "exit_program_mode", None)
    if callable(exit_fn):
        try:
            exit_fn(ser)
        except Exception:
            pass


def _open_serial(port: str, baud: int, cls=None) -> serial.Serial:
    """Open the port with the same line settings CHIRP uses for the driver.

    Some USB programming cables and radio interfaces depend on RTS/DTR or on
    hardware flow control.  CHIRP takes these from the driver class, so the
    port is configured before it is opened.  On Android the USB-host bridge
    replaces the Linux serial port.
    """
    if android_serial.is_android_port(port):
        try:
            return android_serial.open_port(port, int(baud or 9600), timeout=0.1, write_timeout=1.5)
        except android_serial.AndroidSerialError as exc:
            raise ChirpError(f"Could not open the Android USB cable: {exc}") from exc
    wants_rts = bool(getattr(cls, "WANTS_RTS", True)) if cls is not None else True
    wants_dtr = bool(getattr(cls, "WANTS_DTR", True)) if cls is not None else True
    hardware_flow = bool(getattr(cls, "HARDWARE_FLOW", False)) if cls is not None else False
    ser = None
    try:
        ser = serial.Serial(
            port=None,
            baudrate=int(baud or 9600),
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.25,
            write_timeout=2.0,
            rtscts=hardware_flow,
        )
        ser.rts = wants_rts
        ser.dtr = wants_dtr
        ser.port = port
        ser.open()
        return ser
    except (serial.SerialException, OSError, ValueError) as exc:
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        if getattr(exc, "errno", None) == errno.EACCES or "Permission denied" in str(exc):
            raise ChirpPermissionError(
                f"Permission denied opening {port}. Run: sudo chmod 666 {port}, "
                "or add your user to the dialout group and log in again. "
                "For a permanent rule for any USB programming cable chip "
                "(CH340/CH341, PL2303, CP2102, FTDI), see README.md (USB serial permission on Linux)."
            ) from exc
        raise ChirpError(f"Could not open {port}: {exc}") from exc


def _friendly_error(exc: Exception) -> str:
    msg = str(exc).strip() or exc.__class__.__name__
    return msg


def _looks_like_no_answer(msg: str) -> bool:
    low = msg.lower()
    return any(key in low for key in (
        "no response", "did not respond", "no answer", "timeout", "timed out",
        "did not answer", "not respond", "no data", "short ident",
    ))


def _looks_like_model_mismatch(msg: str) -> bool:
    low = msg.lower()
    return any(key in low for key in (
        "incorrect radio model", "model/version mismatch", "model mismatch",
        "version mismatch", "wrong radio", "different radio",
    ))


def download_port(port: str, driver_name: str) -> bytes:
    """Download the complete memory image from *port* with a CHIRP driver.

    Like CHIRP's download dialog, the driver's ``detect_from_serial()`` runs
    before ``sync_in()``.  Some drivers need that step to put the radio into
    programming mode (for example AnyTone_778UV sends ``PROGRAM`` there), and
    it can detect a different variant class for the same radio family (for
    example AnyTone_778UV_VOX).  If the radio is a different model than the
    selected driver, the read stops with :class:`ChirpModelMismatch` so the
    caller can select the matching model.
    """
    cls = driver_class(driver_name)
    baud = int(getattr(cls, "BAUD_RATE", 9600) or 9600)
    android_serial.begin_operation()
    ser = _open_serial(port, baud, cls)
    completed = False
    try:
        active_cls = cls
        try:
            detected = cls.detect_from_serial(ser)
        except NotImplementedError:
            detected = cls
        except Exception as exc:
            if _is_cancel_error(exc):
                raise ChirpCancelled("Cancelled.") from exc
            msg = _friendly_error(exc)
            no_response = getattr(_CONST.get("errors"), "RadioNoResponse", None)
            if (no_response is not None and isinstance(exc, no_response)) or _looks_like_no_answer(msg):
                raise ChirpNoResponse(msg) from exc
            if _looks_like_model_mismatch(msg):
                expected = _driver_label(driver_name, cls)
                raise ChirpModelMismatch(
                    f"Radio model mismatch: the connected radio did not match the selected "
                    f"{expected} ({msg}). "
                    "Select the matching model, or choose Auto-detect, then detect again.",
                    expected=expected,
                ) from exc
            raise ChirpError(msg) from exc
        if isinstance(detected, type) and detected is not cls:
            actual_driver = driver_name_for_class(detected) or getattr(detected, "__name__", "another driver")
            actual = _driver_label(actual_driver, detected)
            expected = _driver_label(driver_name, cls)
            raise ChirpModelMismatch(
                f"Radio model mismatch: the connected radio is {actual}, "
                f"not the selected {expected}. "
                "Select the matching model, or choose Auto-detect, then detect again.",
                actual=actual,
                expected=expected,
            )
        if isinstance(detected, type):
            active_cls = detected
        radio = active_cls(ser)
        radio.status_fn = _noop_status
        try:
            radio.sync_in()
        except Exception as exc:
            if _is_cancel_error(exc):
                raise ChirpCancelled("Read cancelled.") from exc
            msg = _friendly_error(exc)
            if _looks_like_no_answer(msg):
                raise ChirpNoResponse(msg) from exc
            raise ChirpError(msg) from exc
        try:
            raw = bytes(radio.get_mmap().get_packed())
        except Exception as exc:
            raise ChirpError(f"Radio driver returned no memory image: {exc}") from exc
        if not raw:
            raise ChirpError("Radio driver returned an empty memory image.")
        completed = True
        return raw
    finally:
        if not completed:
            android_serial.end_operation()
            _exit_program_mode(ser, cls)
        try:
            ser.close()
        except Exception:
            pass


def upload_port(port: str, driver_name: str, raw: bytes) -> None:
    """Write a complete memory image to *port* with a CHIRP driver."""
    cls = driver_class(driver_name)
    baud = int(getattr(cls, "BAUD_RATE", 9600) or 9600)
    android_serial.begin_operation()
    ser = _open_serial(port, baud, cls)
    completed = False
    try:
        try:
            radio = cls(ser)
            radio.status_fn = _noop_status
            radio._mmap = _CONST["memmap"].MemoryMapBytes(bytes(raw))
            radio.process_mmap()
            radio.sync_out()
        except Exception as exc:
            if _is_cancel_error(exc):
                raise ChirpCancelled("Write cancelled.") from exc
            raise ChirpError(_friendly_error(exc)) from exc
        completed = True
    finally:
        if not completed:
            android_serial.end_operation()
            _exit_program_mode(ser, cls)
        try:
            ser.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Channel conversion
# ---------------------------------------------------------------------------


def _empty_channel(slot: int) -> dict:
    return {
        "slot": slot, "empty": True, "rx_mhz": None, "tx_mhz": None, "name": "",
        "rx_tone": "", "tx_tone": "", "mode": "FM", "power": "Low", "skip": False,
        "pttid": "Off", "bcl": False, "freqhop": False,
    }


def _ctcss_text(value) -> str:
    if value in (None, 0, 0.0, ""):
        return ""
    try:
        return f"{float(value):.1f}"
    except (TypeError, ValueError):
        return ""


def _dtcs_text(code, polarity: str) -> str:
    if code in (None, 0, ""):
        return ""
    try:
        return f"D{int(code):03d}{(polarity or 'N').upper()}"
    except (TypeError, ValueError):
        return ""


def _decode_tones(mem) -> tuple[str, str]:
    common = _CONST["common"]
    tmode = mem.tmode or ""
    pol = mem.dtcs_polarity or "NN"
    p_tx = pol[0] if len(pol) > 0 else "N"
    p_rx = pol[1] if len(pol) > 1 else "N"
    rx = ""
    tx = ""
    rx_dtcs = getattr(mem, "rx_dtcs", mem.dtcs)
    if tmode == "Tone":
        tx = _ctcss_text(mem.rtone)
    elif tmode == "TSQL":
        rx = tx = _ctcss_text(mem.ctone or mem.rtone)
    elif tmode == "DTCS":
        tx = _dtcs_text(mem.dtcs, p_tx)
        rx = _dtcs_text(rx_dtcs, p_rx)
    elif tmode == "Cross":
        parts = (mem.cross_mode or "Tone->Tone").split("->", 1)
        tx_mode = parts[0] if len(parts) > 0 else ""
        rx_mode = parts[1] if len(parts) > 1 else ""
        if tx_mode == "Tone":
            tx = _ctcss_text(mem.rtone)
        elif tx_mode == "DTCS":
            tx = _dtcs_text(mem.dtcs, p_tx)
        if rx_mode == "Tone":
            rx = _ctcss_text(mem.ctone)
        elif rx_mode == "DTCS":
            rx = _dtcs_text(rx_dtcs, p_rx)
    return rx, tx


def _decode_memory(mem, slot: int, features) -> dict:
    if mem.empty:
        return _empty_channel(slot)
    freq = round(mem.freq / 1_000_000.0, 5)
    duplex = mem.duplex or ""
    if duplex == "off":
        tx = None
    elif duplex == "split":
        tx = round(mem.offset / 1_000_000.0, 5)
    elif duplex == "+":
        tx = round((mem.freq + mem.offset) / 1_000_000.0, 5)
    elif duplex == "-":
        tx = round((mem.freq - mem.offset) / 1_000_000.0, 5)
    else:
        tx = freq
    mode = mem.mode or "FM"
    if mode == "WFM":
        mode = "FM"
    if mode not in ("FM", "NFM", "AM"):
        mode = "FM"
    if mem.power is not None:
        power = str(mem.power)
    elif features.valid_power_levels:
        power = str(features.valid_power_levels[0])
    else:
        power = "Low"
    rx_tone, tx_tone = _decode_tones(mem)
    return {
        "slot": slot,
        "empty": False,
        "rx_mhz": freq,
        "tx_mhz": tx,
        "name": (mem.name or "").rstrip(),
        "rx_tone": rx_tone,
        "tx_tone": tx_tone,
        "mode": mode,
        "power": power,
        "skip": mem.skip == "S",
        "pttid": "Off",
        "bcl": False,
        "freqhop": False,
    }


_TONE_RE = re.compile(r"^(?:DCS|D|DTCS)?\s*([0-7]{1,3})\s*([NR])?$")


def _parse_tone(text) -> tuple[str, object]:
    value = str(text or "").strip().upper()
    if value in ("", "NONE", "OFF", "-"):
        return "", None
    if value.startswith(("D", "DCS", "DTCS")):
        match = _TONE_RE.match(value)
        if not match:
            raise ChirpValidationError(f"Tone {text!r} is not valid. Use a CTCSS value like 100.0, or DCS like D023N.")
        code = int(match.group(1), 10)
        if code > 754:
            raise ChirpValidationError(f"DCS code {text!r} must be 000-754")
        return "DTCS", (code, match.group(2) or "N")
    try:
        hz = float(value)
    except ValueError as exc:
        raise ChirpValidationError(f"Tone {text!r} is not valid. Use a CTCSS value like 100.0, or DCS like D023N.") from exc
    if not 50.0 <= hz <= 300.0:
        raise ChirpValidationError(f"CTCSS tone {text!r} must be between 50.0 and 300.0 Hz")
    return "Tone", hz


def _encode_tones(mem, ch: dict, features) -> None:
    rx_mode, rx_val = _parse_tone(ch.get("rx_tone", ""))
    tx_mode, tx_val = _parse_tone(ch.get("tx_tone", ""))

    def side_mode(mode: str) -> str:
        return mode if mode in ("Tone", "DTCS") else ""

    if not rx_mode and not tx_mode:
        mem.tmode = ""
        return
    if rx_mode == "Tone" and tx_mode == "Tone" and abs(rx_val - tx_val) < 0.01:
        mem.tmode = "TSQL"
        mem.rtone = tx_val
        mem.ctone = tx_val
        return
    if rx_mode == "DTCS" and tx_mode == "DTCS" and rx_val[0] == tx_val[0]:
        mem.tmode = "DTCS"
        mem.dtcs = tx_val[0]
        mem.rx_dtcs = rx_val[0]
        mem.dtcs_polarity = f"{tx_val[1]}{rx_val[1]}"
        return
    if tx_mode == "Tone" and not rx_mode:
        mem.tmode = "Tone"
        mem.rtone = tx_val
        return

    cross = f"{side_mode(tx_mode)}->{side_mode(rx_mode)}"
    valid_cross = list(getattr(features, "valid_cross_modes", []) or [])
    if valid_cross and cross not in valid_cross:
        raise ChirpValidationError(
            f"Tone combination TX {ch.get('tx_tone') or 'None'} / RX {ch.get('rx_tone') or 'None'} "
            "is not supported by this radio."
        )
    mem.tmode = "Cross"
    mem.cross_mode = cross
    polarity = "NN"
    if tx_mode == "Tone":
        mem.rtone = tx_val
    elif tx_mode == "DTCS":
        mem.dtcs = tx_val[0]
        polarity = f"{tx_val[1]}N"
    if rx_mode == "Tone":
        mem.ctone = rx_val
    elif rx_mode == "DTCS":
        mem.rx_dtcs = rx_val[0]
        polarity = f"{polarity[0]}{rx_val[1]}"
    mem.dtcs_polarity = polarity


def _encode_memory(radio, ch: dict, number: int, features, slot_label: str) -> None:
    common = _CONST["common"]
    mem = common.Memory()
    mem.number = number
    if ch.get("empty"):
        mem.empty = True
        radio.set_memory(mem)
        return

    label = slot_label
    if ch.get("name"):
        label = f"{slot_label} ({ch.get('name')})"
    try:
        rx = float(ch.get("rx_mhz"))
    except (TypeError, ValueError) as exc:
        raise ChirpValidationError(f"{label}: RX frequency is required") from exc
    if rx <= 0:
        raise ChirpValidationError(f"{label}: RX frequency is required")
    mem.freq = int(round(rx * 1_000_000.0))

    tx_value = ch.get("tx_mhz")
    tx = None
    if tx_value not in (None, ""):
        try:
            tx = float(tx_value)
        except (TypeError, ValueError) as exc:
            raise ChirpValidationError(f"{label}: TX frequency must be a number or blank") from exc
    valid_duplex = list(features.valid_duplexes or ["", "off", "+", "-", "split"])
    if tx is None:
        if "off" in valid_duplex:
            mem.duplex = "off"
        else:
            mem.duplex = ""
        mem.offset = 0
    elif abs(tx - rx) < 1e-6:
        mem.duplex = ""
        mem.offset = 0
    else:
        diff = int(round(abs(tx - rx) * 1_000_000.0))
        if tx > rx and "+" in valid_duplex:
            mem.duplex = "+"
            mem.offset = diff
        elif tx < rx and "-" in valid_duplex:
            mem.duplex = "-"
            mem.offset = diff
        elif "split" in valid_duplex:
            mem.duplex = "split"
            mem.offset = int(round(tx * 1_000_000.0))
        else:
            raise ChirpValidationError(f"{label}: this radio does not support an offset to {tx:.5f} MHz")

    name = str(ch.get("name") or "")
    max_len = int(getattr(features, "valid_name_length", 0) or 8)
    if len(name) > max_len:
        raise ChirpValidationError(f"{label}: name is longer than {max_len} characters")
    charset = getattr(features, "valid_characters", None)
    if charset:
        bad = [c for c in name if c not in charset]
        if bad:
            raise ChirpValidationError(f"{label}: name contains unsupported character {bad[0]!r}")
    mem.name = name

    mode = str(ch.get("mode") or "FM").upper()
    valid_modes = [str(m) for m in (features.valid_modes or ["FM"])]
    if mode not in valid_modes:
        if mode == "FM" and "WFM" in valid_modes:
            mode = "WFM"
        elif mode == "FM" and "NFM" in valid_modes:
            mode = "NFM"
        else:
            raise ChirpValidationError(
                f"{label}: mode {mode} is not supported (use one of {', '.join(valid_modes)})"
            )
    mem.mode = mode
    _encode_tones(mem, ch, features)

    skip_value = "S" if ch.get("skip") else ""
    valid_skips = list(getattr(features, "valid_skips", []) or [])
    if skip_value in valid_skips:
        mem.skip = skip_value

    power_text = str(ch.get("power") or "")
    levels = list(getattr(features, "valid_power_levels", []) or [])
    match = next((level for level in levels if str(level) == power_text), None)
    if levels and match is None:
        raise ChirpValidationError(
            f"{label}: power {power_text!r} is not supported (use one of {', '.join(str(l) for l in levels)})"
        )
    mem.power = match

    try:
        problems = radio.validate_memory(mem) or []
    except Exception:
        problems = []
    for problem in problems:
        if isinstance(problem, common.ValidationWarning):
            continue
        raise ChirpValidationError(f"{label}: {problem}")
    try:
        radio.set_memory(mem)
    except Exception as exc:
        raise ChirpValidationError(f"{label}: {exc}") from exc


# ---------------------------------------------------------------------------
# Settings conversion
# ---------------------------------------------------------------------------


def _flatten_group(group, prefix: tuple, defs: list, values: dict, group_label: str) -> None:
    try:
        items = list(group)
    except Exception:
        return
    for index, item in enumerate(items):
        path = prefix + (index,)
        key = "chirp:" + ":".join(str(p) for p in path)
        is_group = not hasattr(item, "value")
        if is_group:
            try:
                sub = item.get_shortname() or item.get_name() or ""
            except Exception:
                sub = ""
            label = f"{group_label} / {sub}" if group_label and sub else (sub or group_label)
            _flatten_group(item, path, defs, values, label)
            continue
        try:
            value_obj = item.value
            if value_obj is None:
                continue
            raw_value = value_obj.get_value()
        except Exception:
            continue
        try:
            label = item.get_shortname() or item.get_name() or key
        except Exception:
            label = key
        options = None
        if hasattr(value_obj, "get_options"):
            try:
                options = [str(o) for o in value_obj.get_options()]
            except Exception:
                options = []
            kind = "select"
            value = "" if raw_value is None else str(raw_value)
            defs.append({
                "key": key, "label": str(label), "group": group_label, "kind": kind,
                "options": options, "help": "", "value": value, "maxlength": 64,
            })
        elif isinstance(raw_value, bool):
            kind = "bool"
            value = bool(raw_value)
            defs.append({
                "key": key, "label": str(label), "group": group_label, "kind": kind,
                "options": None, "help": "", "value": value,
            })
        else:
            kind = "text"
            value = "" if raw_value is None else str(raw_value).rstrip()
            defs.append({
                "key": key, "label": str(label), "group": group_label, "kind": kind,
                "options": None, "help": "", "value": value, "maxlength": 64,
            })
        values[key] = value


def _decode_settings(radio) -> tuple[dict, list[dict], list[str]]:
    warnings: list[str] = []
    defs: list[dict] = []
    values: dict = {}
    try:
        groups = radio.get_settings()
    except Exception as exc:
        warnings.append(f"Settings could not be decoded by the CHIRP driver: {exc}")
        return values, defs, warnings
    if not groups:
        return values, defs, warnings
    try:
        group_list = list(groups)
    except Exception:
        return values, defs, warnings
    for gi, group in enumerate(group_list):
        try:
            group_label = group.get_shortname() or group.get_name() or f"Settings {gi + 1}"
        except Exception:
            group_label = f"Settings {gi + 1}"
        _flatten_group(group, (gi,), defs, values, group_label)
    return values, defs, warnings


def _apply_settings(radio, incoming: dict) -> None:
    wanted = {k: v for k, v in (incoming or {}).items() if isinstance(k, str) and k.startswith("chirp:")}
    if not wanted:
        return
    try:
        groups = radio.get_settings()
    except Exception as exc:
        raise ChirpValidationError(f"Settings could not be loaded for editing: {exc}") from exc
    if not groups:
        return
    groups = list(groups)
    changed = False
    for key, value in wanted.items():
        try:
            path = tuple(int(part) for part in key.split(":")[1:])
        except ValueError:
            continue
        node = groups
        item = None
        try:
            for index in path:
                node = list(node)[index]
            item = node
        except Exception:
            continue
        value_obj = getattr(item, "value", None)
        if value_obj is None:
            continue
        try:
            if hasattr(value_obj, "get_mutable") and not value_obj.get_mutable():
                continue
            current = value_obj.get_value()
        except Exception:
            continue
        try:
            if hasattr(value_obj, "get_options"):
                value_obj.set_value(str(value))
            elif isinstance(current, bool):
                value_obj.set_value(value in (True, 1, "1", "true", "True", "on", "On"))
            elif isinstance(current, int):
                value_obj.set_value(int(float(str(value))))
            elif isinstance(current, float):
                value_obj.set_value(float(str(value)))
            else:
                value_obj.set_value(str(value))
            changed = True
        except Exception as exc:
            try:
                label = item.get_shortname() or item.get_name() or key
            except Exception:
                label = key
            raise ChirpValidationError(f"{label}: {exc}") from exc
    if changed:
        try:
            radio.set_settings(groups)
        except Exception as exc:
            raise ChirpValidationError(f"Could not apply settings: {exc}") from exc


# ---------------------------------------------------------------------------
# Full state decode / encode
# ---------------------------------------------------------------------------


def decode_state(raw: bytes, model: dict, port: str, ident: bytes | None = None) -> dict:
    cls = driver_class(model.get("chirp_driver") or model.get("key"))
    memmap = _CONST["memmap"]
    try:
        radio = cls(memmap.MemoryMapBytes(bytes(raw)))
    except Exception as exc:
        raise ChirpError(f"Could not load the {model.get('name', 'radio')} image: {exc}") from exc
    try:
        features = radio.get_features()
    except Exception as exc:
        raise ChirpError(f"Could not read {model.get('name', 'radio')} features: {exc}") from exc
    bounds = features.memory_bounds or (1, 0)
    lo, hi = int(bounds[0]), int(bounds[1])
    slot_count = max(0, hi - lo + 1)
    channels = []
    for slot in range(1, slot_count + 1):
        try:
            mem = radio.get_memory(lo + slot - 1)
            channels.append(_decode_memory(mem, slot, features))
        except Exception as exc:
            channels.append(_empty_channel(slot))
            LOG.warning("Could not decode slot %s: %s", slot, exc)
    settings, defs, warnings = _decode_settings(radio)
    info = identity_info(port, model, ident)
    info["channels"] = slot_count
    info["name_length"] = int(getattr(features, "valid_name_length", 0) or info.get("name_length", 8))
    modes = [str(m).upper() for m in (features.valid_modes or []) if str(m).upper() in ("FM", "NFM", "AM")]
    if modes:
        info["modes"] = modes
    info["power_levels"] = [str(p) for p in (features.valid_power_levels or [])] or info["power_levels"]
    bands = _clean_bands(features.valid_bands) or info["coverage"]["rx"] and [
        [item["start"], item["end"]] for item in info["coverage"]["rx"]
    ]
    if bands:
        info["coverage"]["rx"] = [
            {"start": lo, "end": hi, "label": f"RX/TX band {lo:g}-{hi:g} MHz"} for lo, hi in bands
        ]
        info["coverage"]["tx"] = [
            {"start": lo, "end": hi, "label": f"RX/TX band {lo:g}-{hi:g} MHz"} for lo, hi in bands
        ]
        info["coverage"]["rx_total"] = {"start": min(b[0] for b in bands), "end": max(b[1] for b in bands)}
    info["coverage"]["channels"] = slot_count
    info["coverage"]["power_levels"] = info["power_levels"]
    return {
        "radio": info,
        "channels": channels,
        "settings": settings,
        "setting_defs": defs,
        "fm": {"presets": [], "slot_count": 0, "vfo": 0.0},
        "warnings": warnings,
    }


def encode_state(baseline: bytes, state: dict, model: dict) -> bytes:
    cls = driver_class(model.get("chirp_driver") or model.get("key"))
    memmap = _CONST["memmap"]
    try:
        radio = cls(memmap.MemoryMapBytes(bytes(baseline)))
    except Exception as exc:
        raise ChirpValidationError(f"Could not load the radio image for editing: {exc}") from exc
    try:
        features = radio.get_features()
    except Exception as exc:
        raise ChirpValidationError(f"Could not read radio features: {exc}") from exc
    bounds = features.memory_bounds or (1, 0)
    lo, hi = int(bounds[0]), int(bounds[1])
    slot_count = max(0, hi - lo + 1)
    channels = state.get("channels")
    if channels is None:
        raise ChirpValidationError("Channel list is missing")
    by_slot = {}
    for ch in channels:
        try:
            by_slot[int(ch.get("slot", 0))] = ch
        except (TypeError, ValueError, AttributeError):
            continue
    for slot in range(1, slot_count + 1):
        ch = by_slot.get(slot)
        if ch is None:
            continue
        _encode_memory(radio, ch, lo + slot - 1, features, f"Channel {slot}")
    if state.get("settings") is not None:
        _apply_settings(radio, state["settings"])
    try:
        out = bytes(radio.get_mmap().get_packed())
    except Exception as exc:
        raise ChirpValidationError(f"Could not build the radio image: {exc}") from exc
    if len(out) != len(baseline):
        raise ChirpValidationError(
            f"Internal error: encoded image is {len(out)} bytes, expected {len(baseline)}"
        )
    return out


class ChirpRadio:
    """Handle used by the app after reading a radio with a CHIRP driver."""

    def __init__(self, port: str, driver_name: str, raw: bytes | None = None):
        self.port = port
        self.driver_name = driver_name
        self.raw = raw
        self.ident = pseudo_ident(driver_name)

    def upload(self, raw: bytes, expected_ident: bytes | None = None) -> None:
        if expected_ident is not None and expected_ident != self.ident:
            raise ChirpError("The connected radio does not match this configuration.")
        upload_port(self.port, self.driver_name, raw)
        self.raw = bytes(raw)
