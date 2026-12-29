"""TIDRADIO TD-H3 (stock firmware) serial driver and memory codec.

The serial protocol and memory layout follow the public CHIRP tdh8 driver
(TIDRADIO TD-H3) and were written so the app can talk to the radio without
depending on CHIRP.  All memory addresses are physical EEPROM addresses.
"""

from __future__ import annotations

import errno
import logging
import re
import struct
import time

import serial

import android_serial

LOG = logging.getLogger(__name__)

BAUD_RATE = 38400
MEMSIZE = 0x2000
# CHIRP's TD-H3 image starts with the 8-byte model ident; the serial EEPROM
# begins at image offset 8.  All structure offsets below use CHIRP image
# coordinates, so decode/encode wrap the raw EEPROM in an 8-byte prefix.
IMAGE_PREFIX = 8
BLOCK_SIZE = 0x20
TD_H3_MAGIC = b"PVOJH\x5c\x14"

TDH8_CHARSET = (
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz 1234567890"
    "!@#$%^&*()+-=[]:\";'<>?,./"
)

# ---------------------------------------------------------------------------
# Model definitions
# ---------------------------------------------------------------------------

MODELS = {
    b"P31183\xff\xff": {
        "key": "h3",
        "name": "TIDRADIO TD-H3",
        "variant": "Unlocked",
        "channels": 199,
        "name_length": 8,
        "modes": ["FM", "NFM", "AM"],
        "fm_presets": 25,
        "power_levels": ["Low", "High"],
        "power_watts": {"Low": 2.0, "High": 5.0},
        "tx220": False,
    },
    b"P31184\xff\xff": {
        "key": "h3-gmrs",
        "name": "TIDRADIO TD-H3",
        "variant": "GMRS",
        "channels": 199,
        "name_length": 8,
        "modes": ["FM", "NFM", "AM"],
        "fm_presets": 25,
        "power_levels": ["Low", "High"],
        "power_watts": {"Low": 2.0, "High": 5.0},
        "gmrs": True,
        "tx220": False,
    },
    b"P31185\xff\xff": {
        "key": "h3-ham",
        "name": "TIDRADIO TD-H3",
        "variant": "HAM",
        "channels": 199,
        "name_length": 8,
        "modes": ["FM", "NFM", "AM"],
        "fm_presets": 25,
        "power_levels": ["Low", "High"],
        "power_watts": {"Low": 2.0, "High": 5.0},
        "ham": True,
        "tx220": False,
    },
}


class RadioError(Exception):
    """Base error for radio operations."""


class NoRadioResponse(RadioError):
    """The port opened but the radio did not answer the programming magic."""


class RadioPermissionError(RadioError):
    """The serial port is not readable/writable by this user."""


class RadioValidationError(RadioError):
    """The edited configuration cannot be encoded for this radio."""


class RadioModelMismatch(RadioError):
    """The connected radio is not the model this image was saved for."""


class UnsupportedRadioIdent(RadioError):
    """The radio answered, but no local model matches its identification."""

    def __init__(self, ident: bytes, message: str):
        super().__init__(message)
        self.ident = ident


# ---------------------------------------------------------------------------
# Serial protocol
# ---------------------------------------------------------------------------


def _open_serial(port: str) -> serial.Serial:
    if android_serial.is_android_port(port):
        try:
            return android_serial.open_port(port, BAUD_RATE, timeout=0.25, write_timeout=1.5)
        except android_serial.AndroidSerialError as exc:
            raise RadioError(str(exc)) from exc
    try:
        return serial.Serial(
            port,
            BAUD_RATE,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.25,
            write_timeout=1.5,
        )
    except serial.SerialException as exc:
        if getattr(exc, "errno", None) == errno.EACCES or "Permission denied" in str(exc):
            raise RadioPermissionError(
                f"Permission denied opening {port}. Run: sudo chmod 666 {port} "
                "(or add your user to the dialout group and log in again)."
            ) from exc
        raise RadioError(f"Could not open {port}: {exc}") from exc


def _read_exact(ser: serial.Serial, count: int, timeout: float) -> bytes:
    data = b""
    deadline = time.monotonic() + timeout
    while len(data) < count:
        if time.monotonic() > deadline:
            break
        chunk = ser.read(count - len(data))
        if chunk:
            data += chunk
    return data


def _exit_transaction(ser: serial.Serial) -> None:
    """Best-effort end-of-transaction sequence: E -> ACK, then 02 -> ident.

    Some radios reboot or stop replying before both steps, so failures here are
    ignored.  The radio has already been told to leave programming mode by 'E'.
    """
    try:
        ser.write(b"E")
        ser.flush()
        ack = _read_exact(ser, 1, 0.6)
        if ack == b"\x06":
            ser.write(b"\x02")
            ser.flush()
            _read_exact(ser, 8, 0.6)
    except Exception:
        pass


def _finish(ser: serial.Serial, exit_programming: bool = True, delay: float = 0.25) -> None:
    if exit_programming:
        _exit_transaction(ser)
    try:
        ser.close()
    except Exception:
        pass
    if delay:
        time.sleep(delay)


def handshake(ser: serial.Serial) -> bytes:
    """Enter programming mode and return the 8-byte radio identification."""
    ser.timeout = 0.25
    ser.reset_input_buffer()
    ser.write(TD_H3_MAGIC)
    ser.flush()
    ack = _read_exact(ser, 1, 1.2)
    if not ack:
        raise NoRadioResponse("No answer from radio")
    if ack != b"\x06":
        raise NoRadioResponse(f"Radio refused programming mode (answer {ack.hex()})")

    ser.write(b"\x02")
    ser.flush()
    raw = b""
    deadline = time.monotonic() + 1.2
    while time.monotonic() < deadline and len(raw) < 12:
        chunk = ser.read(1)
        if not chunk:
            if len(raw) in (8, 12):
                break
            continue
        raw += chunk
        if len(raw) == 8 and (raw in MODELS or raw[7] == 0xDD):
            break
        if len(raw) >= 12:
            break

    if len(raw) == 12:
        ident = raw[0:1] + raw[3:4] + raw[5:6] + raw[7:12]
    elif len(raw) == 8:
        ident = raw
    else:
        raise RadioError(f"Unexpected identification response from radio ({raw.hex() or 'empty'})")

    ser.write(b"\x06")
    ser.flush()
    ack2 = _read_exact(ser, 1, 0.8)
    if ack2 != b"\x06":
        raise RadioError("Radio did not confirm programming mode")

    if ident not in MODELS:
        try:
            ser.write(b"E")
            ser.flush()
        except Exception:
            pass
        raise UnsupportedRadioIdent(
            ident,
            "This radio answered with an identification that is not in the local models "
            f"({ident.hex()} / {ident!r}). Add a local model file for this radio, then detect again.",
        )
    return ident


def _read_block(ser: serial.Serial, addr: int) -> bytes:
    header = struct.pack(">HB", addr, BLOCK_SIZE)
    ser.write(b"R" + header)
    ser.flush()
    response = _read_exact(ser, 5 + BLOCK_SIZE, 1.0)
    if len(response) != 5 + BLOCK_SIZE:
        raise RadioError(f"Timeout reading block 0x{addr:04X}")
    if response[:4] != b"W" + header:
        raise RadioError(f"Bad reply reading block 0x{addr:04X}: {response[:4].hex()}")
    data = response[4:36]
    checksum = response[36]
    if (sum(data) & 0xFF) != checksum:
        raise RadioError(f"Checksum mismatch reading block 0x{addr:04X}")
    return data


def _write_block(ser: serial.Serial, addr: int, data: bytes) -> None:
    if len(data) != BLOCK_SIZE:
        raise RadioValidationError("Internal error: write block must be 32 bytes")
    cmd = b"W" + struct.pack(">HB", addr, BLOCK_SIZE)
    checksum = sum(data) & 0xFF
    ser.write(cmd + data + bytes([checksum]))
    ser.flush()
    ack = _read_exact(ser, 1, 1.2)
    if ack != b"\x06":
        raise RadioError(f"Radio refused block 0x{addr:04X} (answer {ack.hex() or 'none'})")
    time.sleep(0.004)


class H3Radio:
    """One connected stock-firmware TD-H3."""

    def __init__(self, port: str, ident: bytes | None = None):
        self.port = port
        self.ident = ident
        self.model = MODELS.get(ident) if ident else None

    @classmethod
    def identify(cls, port: str) -> "H3Radio":
        ser = _open_serial(port)
        try:
            ident = handshake(ser)
            return cls(port, ident)
        finally:
            _finish(ser, exit_programming=True, delay=0.2)

    @classmethod
    def download_port(cls, port: str) -> tuple["H3Radio", bytes, dict]:
        """Identify and read the complete 8 KiB EEPROM in one serial session."""
        ser = _open_serial(port)
        try:
            ident = handshake(ser)
            model = MODELS[ident]
            radio = cls(port, ident)
            raw = bytearray(MEMSIZE)
            for addr in range(0, MEMSIZE, BLOCK_SIZE):
                raw[addr:addr + BLOCK_SIZE] = _read_block(ser, addr)
            return radio, bytes(raw), model
        finally:
            _finish(ser, exit_programming=True, delay=0.35)

    def download(self) -> tuple[bytes, dict]:
        """Read the complete 8 KiB EEPROM and return (raw, model_info)."""
        radio, raw, model = self.download_port(self.port)
        self.ident = radio.ident
        self.model = model
        return raw, model

    def upload(self, raw: bytes, expected_ident: bytes | None = None) -> None:
        """Write the complete 8 KiB EEPROM to the radio.

        If *expected_ident* is given, the radio must identify as that model
        before any byte is written.  This blocks a configuration saved for one
        radio type from being sent to a different radio on the same port.
        """
        if len(raw) != MEMSIZE:
            raise RadioValidationError("Internal error: image must be 8192 bytes")
        ser = _open_serial(self.port)
        try:
            ident = handshake(ser)
            if expected_ident is not None and ident != expected_ident:
                expected = MODELS.get(expected_ident, {})
                actual = MODELS.get(ident, {})
                expected_name = f"{expected.get('name', 'radio')} {expected.get('variant', '')}".strip()
                actual_name = f"{actual.get('name', 'radio')} {actual.get('variant', '')}".strip()
                _exit_transaction(ser)
                raise RadioModelMismatch(
                    f"This configuration was saved for {expected_name}, but the connected radio is "
                    f"{actual_name}. Writing was stopped before any data was sent."
                )
            self.ident = ident
            self.model = MODELS[ident]
            # Read one block first, as the CHIRP driver does, to confirm cloning.
            _read_block(ser, 0x1B40)
            for addr in range(0, MEMSIZE, BLOCK_SIZE):
                _write_block(ser, addr, bytes(raw[addr:addr + BLOCK_SIZE]))
            # Leave programming mode cleanly before verification reads it back.
            _exit_transaction(ser)
        finally:
            ser.close()
        time.sleep(1.0)


# ---------------------------------------------------------------------------
# BCD and tone helpers
# ---------------------------------------------------------------------------


def bcd_decode(data: bytes) -> int | None:
    """Decode little-endian packed BCD.  Return None for non-BCD digits."""
    value = 0
    for byte in reversed(data):
        hi, lo = byte >> 4, byte & 0x0F
        if hi > 9 or lo > 9:
            return None
        value = value * 100 + hi * 10 + lo
    return value


def bcd_encode(value: int, length: int) -> bytes:
    out = bytearray(length)
    for i in range(length):
        value, lo = divmod(int(value), 10)
        value, hi = divmod(value, 10)
        out[i] = (hi << 4) | lo
    return bytes(out)


def _freq_to_raw(mhz: float) -> int:
    return int(round(float(mhz) * 100000))


def _raw_to_freq(raw_value: int) -> float:
    return raw_value / 100000.0


def decode_freq(data: bytes) -> float | None:
    if data == b"\xff" * len(data):
        return None
    value = bcd_decode(data)
    if value is None or value == 0:
        return None
    return round(_raw_to_freq(value), 5)


def encode_freq(mhz: float | None) -> bytes:
    if mhz is None:
        return b"\xff\xff\xff\xff"
    raw = _freq_to_raw(mhz)
    if raw <= 0 or raw > 99999999:
        raise RadioValidationError(f"Frequency {mhz} MHz is out of range")
    return bcd_encode(raw, 4)


_DCS_RE = re.compile(r"^(?:DCS|D|DTCS)?\s*([0-7]{1,3})\s*([NR])?$")


def _tone_raw_value(data: bytes) -> int:
    """Decode a 2-byte tone the way CHIRP does.

    DCS polarity flags live in the high nibble of the second byte (0x80 / 0xC0),
    so this deliberately allows nibbles above 9, just as CHIRP's BCD class does.
    """
    value = 0
    for byte in reversed(data):
        value = value * 100 + (byte >> 4) * 10 + (byte & 0x0F)
    return value


def decode_tone(data: bytes) -> str:
    if data == b"\xff" * len(data):
        return ""
    value = _tone_raw_value(data)
    if value == 0:
        return ""
    if value >= 12000:
        return f"D{value - 12000:03d}R"
    if value >= 8000:
        return f"D{value - 8000:03d}N"
    return f"{value / 10.0:.1f}"


def encode_tone(text) -> bytes:
    """Encode a tone string.

    Accepted forms: ""/None/None, "100.0" (CTCSS Hz), "D023N", "D023R",
    "DCS 023 N".  DCS polarity defaults to normal.
    """
    if text is None:
        return b"\xff\xff"
    s = str(text).strip().upper()
    if s in ("", "NONE", "OFF", "-"):
        return b"\xff\xff"

    # CTCSS has a decimal point or is in the voice range without a D prefix.
    if not s.startswith(("D", "DCS", "DTCS")):
        try:
            hz = float(s)
        except ValueError:
            hz = None
        if hz is not None:
            if not (50.0 <= hz <= 300.0):
                raise RadioValidationError(f"CTCSS tone {text!r} must be between 50.0 and 300.0 Hz")
            tenths = int(round(hz * 10))
            return bcd_encode(tenths, 2)

    match = _DCS_RE.match(s)
    if not match:
        raise RadioValidationError(
            f"Tone {text!r} is not valid. Use a CTCSS value like 100.0, or DCS like D023N."
        )
    code = int(match.group(1), 10)
    if code > 754:
        raise RadioValidationError(f"DCS code {text!r} must be 000-754")
    polarity = match.group(2) or "N"
    high = bcd_encode(code // 100, 1)[0]
    low = bcd_encode(code % 100, 1)[0]
    flag = 0xC0 if polarity == "R" else 0x80
    return bytes([low, high | flag])


# ---------------------------------------------------------------------------
# Bit helpers
# ---------------------------------------------------------------------------


def _get(raw: bytes | bytearray, addr: int, bit: int, width: int = 1) -> int:
    return (raw[addr] >> bit) & ((1 << width) - 1)


def _put(raw: bytearray, addr: int, bit: int, width: int, value: int) -> None:
    mask = ((1 << width) - 1) << bit
    raw[addr] = (raw[addr] & ~mask) | ((int(value) << bit) & mask)


def _get_lbit(raw: bytes | bytearray, base: int, index: int) -> bool:
    return bool(raw[base + index // 8] & (1 << (index % 8)))


def _put_lbit(raw: bytearray, base: int, index: int, value: bool) -> None:
    mask = 1 << (index % 8)
    if value:
        raw[base + index // 8] |= mask
    else:
        raw[base + index // 8] &= ~mask & 0xFF


# ---------------------------------------------------------------------------
# Settings metadata
# ---------------------------------------------------------------------------

LIGHT_LIST = ["CONT", "5s", "10s", "15s", "30s"]
MDF_LIST = ["Frequency", "Name"]
SAVE_LIST = ["Off", "1:1", "1:2", "1:3", "1:4", "1:8"]
STEP_LIST = ["2.5", "5.0", "6.25", "10.0", "12.5", "25.0"]
SCAN_MODE_LIST = ["TO", "CO", "SE"]
PRIO_LIST = ["Edit", "Busy"]
ROGER_LIST = ["Off", "TONE1", "TONE2"]
BRIGHTNESS_LIST = ["1", "2", "3", "4", "5"]
SHORT_KEY_LIST = ["None", "FM Radio", "Lamp", "Monitor", "TONE", "Alarm", "Weather"]
LONG_KEY_LIST = ["None", "FM Radio", "Lamp", "Monitor", "TONE", "Alarm", "Weather"]
RTONE_LIST = ["1000 Hz", "1450 Hz", "1750 Hz", "2100 Hz"]
LANG_LIST = ["Chinese", "English"]
ALARM_LIST = ["On site", "Alarm"]
TOT_LIST = ["Off", "30S", "60S", "90S", "120S", "150S", "180S", "210S"]
SCAN_BAND_LIST = ["All", "0.5M", "1.0M", "1.5M", "2.0M", "2.5M", "3.0M", "3.5M", "4.0M", "4.5M", "5.0M"]
VOX_GAIN = ["Off", "1", "2", "3", "4", "5"]
VOX_DELAY = ["1.05s", "2.0s", "3.0s"]
BREATH_LED = ["Off", "5S", "10S", "15S", "30S"]
PONMSG_LIST = ["Off", "Msg", "Icon"]
MIC_GAIN = [str(i) for i in range(10)]
DTMF_AUTO_RESET = ["Off", "5S", "10S", "15S"]
DTMF_RESPONSE = ["NULL", "RING", "REPLY", "BOTH"]
DTMF_SPEED = ["80ms", "90ms", "100ms", "110ms", "120ms", "130ms", "140ms", "150ms"]
OFFSET_DIR = ["Off", "-", "+"]
VFO_WORKMODE = ["VFO", "VFO+CH", "CH Mode"]
FM_WORKMODE = ["VFO", "CH"]
BANDWIDTH_LIST = ["Wide", "Narrow"]
GROUPCODE = ["", "Off", "*", "#", "A", "B", "C", "D"]
FM_CHANNEL_OPTIONS = [str(i) for i in range(26)]


def _field(key, label, group, kind="select", options=None, help_text="", **extra):
    return {
        "key": key,
        "label": label,
        "group": group,
        "kind": kind,
        "options": options,
        "help": help_text,
        **extra,
    }


# key -> (address, least-significant bit position, width)
BIT_FIELDS = {
    "squelch": (0xCB1, 0, 8),
    "ligcon": (0xCB5, 0, 8),
    "voiceprompt": (0xCA9, 0, 1),
    "keyautolock": (0xCA9, 4, 1),
    "mdfa": (0xCAA, 2, 1),
    "mdfb": (0xCAB, 4, 1),
    "save": (0xCB4, 0, 8),
    "dbrx": (0xCAB, 2, 1),
    "astep": (0xCB0, 4, 4),
    "bstep": (0xCB0, 0, 4),
    "scanmode": (0xCA9, 6, 2),
    "pritx": (0xCA8, 0, 1),
    "btnvoice": (0xCA9, 2, 1),
    "rogerprompt": (0xCB3, 6, 2),
    "txled": (0xCA8, 7, 1),
    "rxled": (0xCA8, 6, 1),
    "onlychmode": (0xCB7, 7, 1),
    "ssidekey1": (0x0C99, 0, 8),
    "lsidekey3": (0x0C9C, 0, 8),
    "tonevoice": (0xCAA, 4, 2),
    "tailclean": (0xCAF, 6, 1),
    "lsidekey4": (0x0C9D, 0, 8),
    "lang": (0xCB3, 1, 1),
    "alarm": (0xCB7, 0, 1),
    "amband": (0xCB7, 1, 1),
    "tot": (0xCB2, 0, 8),
    "tx220": (0xCB3, 4, 1),
    "tx350": (0xCB3, 3, 1),
    "tx500": (0xCB3, 2, 1),
    "scanband": (0xCA4, 0, 4),
    "voxgain": (0xCAF, 0, 3),
    "voxdelay": (0xCB6, 0, 8),
    "breathled": (0xCB7, 4, 3),
    "ponmsg": (0xCAB, 6, 2),
    "micgain": (0x1F28, 0, 8),
    "fmworkmode": (0xCAA, 7, 1),
    "fmroad": (0xCAE, 0, 8),
    "fmrec": (0xCAA, 3, 1),
    "aworkmode": (0xCAA, 0, 2),
    "bworkmode": (0xCAB, 0, 2),
    "kill": (0xCAF, 4, 1),
    "stun": (0xCAF, 3, 1),
    "dtmfst": (0xCA8, 1, 1),
    "dtmfdecode": (0xCA0, 7, 1),
    "dtmfautorst": (0xCA1, 0, 2),
    "dtmfdecoderesp": (0xCA2, 0, 2),
    "dtmfspeed": (0xCA3, 0, 3),
}

# DTMF strings: key -> (address, length)
DTMF_STRINGS = {
    "icode": (0x1828, 3),
    "group1": (0x1838, 7),
    "group2": (0x1848, 7),
    "group3": (0x1858, 7),
    "group4": (0x1868, 7),
    "group5": (0x1878, 7),
    "group6": (0x1888, 7),
    "group7": (0x1898, 7),
    "group8": (0x18A8, 7),
    "scode": (0x18C8, 7),
    "ecode": (0x18D8, 7),
    "stuncode": (0x1808, 16),
    "killcode": (0x1818, 16),
}

MESSAGE_FIELDS = {"msg1": (0x1C08, 16), "msg2": (0x1C18, 16), "msg3": (0x1C28, 16)}

VFO_FIELDS = {
    "a": {"base": 0x1958, "offset_addr": 0x0CB8, "key": "vfo_a"},
    "b": {"base": 0x1968, "offset_addr": 0x0CBC, "key": "vfo_b"},
}


def _build_settings_meta(power_levels):
    g = "Basic Settings"
    ab = "A/B Channel"
    fm = "FM Broadcast"
    dtmf = "DTMF & Security"
    msg = "Power-On Message"
    meta = [
        _field("squelch", "Squelch Level", g, options=[str(i) for i in range(10)]),
        _field("ligcon", "Light Control", g, options=LIGHT_LIST),
        _field("voiceprompt", "Voice Prompt", g, "bool"),
        _field("keyautolock", "Auto Lock", g, "bool"),
        _field("mdfa", "Display A", g, options=MDF_LIST),
        _field("mdfb", "Display B", g, options=MDF_LIST),
        _field("sync", "Display Sync", g, "bool", help_text="Inverts the radio's internal sync bit, as CHIRP does."),
        _field("save", "Power Save", g, options=SAVE_LIST),
        _field("dbrx", "Double RX", g, "bool"),
        _field("astep", "A Tuning Step", g, options=STEP_LIST),
        _field("bstep", "B Tuning Step", g, options=STEP_LIST),
        _field("scanmode", "Scan Mode", g, options=SCAN_MODE_LIST),
        _field("pritx", "Priority TX", g, options=PRIO_LIST),
        _field("btnvoice", "Beep", g, "bool"),
        _field("rogerprompt", "Roger Tone", g, options=ROGER_LIST),
        _field("brightness", "Brightness", g, options=BRIGHTNESS_LIST),
        _field("txled", "Display LCD (TX)", g, "bool"),
        _field("rxled", "Display LCD (RX)", g, "bool"),
        _field("onlychmode", "Only Channel Mode", g, "bool"),
        _field("ssidekey1", "PF1 Key (Short)", g, options=SHORT_KEY_LIST),
        _field("lsidekey3", "PF1 Key (Long)", g, options=LONG_KEY_LIST),
        _field("tonevoice", "Repeater Tone", g, options=RTONE_LIST),
        _field("tailclean", "QT/DQT Tail", g, "bool"),
        _field("lang", "Language", g, options=LANG_LIST),
        _field("alarm", "Alarm Mode", g, options=ALARM_LIST),
        _field("amband", "AM Band", g, "bool"),
        _field("tot", "Time-Out Timer", g, options=TOT_LIST),
        _field("tx220", "TX on 222-225 MHz", g, "bool", help_text="HAM variant only. Adds the 1.25 m band to TX coverage."),
        _field("tx350", "TX on 350 MHz", g, "bool", help_text="Variant dependent; leave off unless your radio supports it."),
        _field("tx500", "TX on 500 MHz", g, "bool", help_text="Variant dependent; leave off unless your radio supports it."),
        _field("scanband", "Scan Band", g, options=SCAN_BAND_LIST),
        _field("voxgain", "VOX Gain", g, options=VOX_GAIN),
        _field("voxdelay", "VOX Delay", g, options=VOX_DELAY),
        _field("breathled", "Breath LED", g, options=BREATH_LED),
        _field("ponmsg", "Power-On Message Mode", g, options=PONMSG_LIST),
        _field("micgain", "Mic Gain", g, options=MIC_GAIN),
        # A/B VFOs
        _field("vfo_a_freq", "A RX Frequency (MHz)", ab, "mhz"),
        _field("vfo_a_offset", "A Offset Frequency (MHz)", ab, "mhz"),
        _field("vfo_a_dir", "A Offset Direction", ab, options=OFFSET_DIR),
        _field("vfo_a_power", "A TX Power", ab, options=power_levels),
        _field("vfo_a_bw", "A Bandwidth", ab, options=BANDWIDTH_LIST),
        _field("vfo_a_bcl", "A Busy Lock", ab, "bool"),
        _field("vfo_a_special", "A Special QT/DQT", ab, "bool"),
        _field("aworkmode", "A Work Mode", ab, options=VFO_WORKMODE),
        _field("vfo_b_freq", "B RX Frequency (MHz)", ab, "mhz"),
        _field("vfo_b_offset", "B Offset Frequency (MHz)", ab, "mhz"),
        _field("vfo_b_dir", "B Offset Direction", ab, options=OFFSET_DIR),
        _field("vfo_b_power", "B TX Power", ab, options=power_levels),
        _field("vfo_b_bw", "B Bandwidth", ab, options=BANDWIDTH_LIST),
        _field("vfo_b_bcl", "B Busy Lock", ab, "bool"),
        _field("vfo_b_special", "B Special QT/DQT", ab, "bool"),
        _field("bworkmode", "B Work Mode", ab, options=VFO_WORKMODE),
        # FM broadcast settings
        _field("fmworkmode", "FM Work Mode", fm, options=FM_WORKMODE),
        _field("fmroad", "FM Channel", fm, options=FM_CHANNEL_OPTIONS),
        _field("fmrec", "FM Broadcast Receive", fm, "bool", help_text="Allows the broadcast FM receiver (CHIRP calls this bit 'Allow Receive')."),
        _field("fmvfo", "FM VFO Frequency (MHz)", fm, "mhz"),
        # DTMF and security
        _field("gcode", "Group Code", dtmf, options=GROUPCODE),
        _field("icode", "ID Code (hex)", dtmf, "text", maxlength=3),
        *[_field(f"group{i}", f"Group {i} Code (hex)", dtmf, "text", maxlength=7) for i in range(1, 9)],
        _field("scode", "PTT ID Start / BOT (hex)", dtmf, "text", maxlength=7),
        _field("ecode", "PTT ID End / EOT (hex)", dtmf, "text", maxlength=7),
        _field("dtmfst", "DTMF Side Tones", dtmf, "bool"),
        _field("dtmfdecode", "DTMF Decode Enable", dtmf, "bool"),
        _field("dtmfautorst", "DTMF Auto Reset", dtmf, options=DTMF_AUTO_RESET),
        _field("dtmfdecoderesp", "DTMF Decode Response", dtmf, options=DTMF_RESPONSE),
        _field("dtmfspeed", "DTMF Speed", dtmf, options=DTMF_SPEED),
        _field("stuncode", "Stun Code (hex)", dtmf, "text", maxlength=16),
        _field("killcode", "Kill Code (hex)", dtmf, "text", maxlength=16),
        _field("stun", "Stun Enabled", dtmf, "bool"),
        _field("kill", "Kill Enabled", dtmf, "bool"),
        # Messages
        _field("msg1", "Power-On Message Line 1", msg, "text", maxlength=16),
        _field("msg2", "Power-On Message Line 2", msg, "text", maxlength=16),
        _field("msg3", "Power-On Message Line 3", msg, "text", maxlength=16),
    ]
    return meta


def _decode_dtmf_string(raw: bytes, addr: int, length: int) -> str:
    out = ""
    for byte in raw[addr:addr + length]:
        if byte == 0xFF:
            break
        out += format(byte & 0x0F, "X")
    return out


def _encode_dtmf_string(raw: bytearray, addr: int, length: int, value) -> None:
    text = re.sub(r"[\s-]", "", str(value or "")).upper()
    if len(text) > length:
        raise RadioValidationError(f"Code {value!r} is longer than {length} hex digits")
    if not re.fullmatch(r"[0-9A-F]*", text):
        raise RadioValidationError(f"Code {value!r} must contain only hex digits 0-9 and A-F")
    for i in range(length):
        raw[addr + i] = int(text[i], 16) if i < len(text) else 0xFF


def _decode_message(raw: bytes, addr: int, length: int) -> str:
    out = ""
    for byte in raw[addr:addr + length]:
        if byte in (0x00, 0xFF):
            break
        out += chr(byte) if 0x20 <= byte <= 0x7E else " "
    return out.rstrip()


def _encode_message(raw: bytearray, addr: int, length: int, value) -> None:
    text = str(value or "")
    # The radio stores fixed 16-byte fields padded with spaces.
    out = bytearray(b" " * length)
    for i, ch in enumerate(text[:length]):
        code = ord(ch)
        if not (0x20 <= code <= 0x7E):
            raise RadioValidationError("Power-on message must use plain ASCII characters")
        out[i] = code
    raw[addr:addr + length] = out


def _select_index(field, value) -> int:
    options = field["options"]
    if field["kind"] == "bool":
        return 1 if value in (True, 1, "1", "true", "True", "on", "On") else 0
    text = str(value)
    if text not in options:
        raise RadioValidationError(
            f"{field['label']}: {value!r} is not one of {', '.join(repr(o) for o in options)}"
        )
    return options.index(text)


def decode_settings(raw: bytes, model: dict) -> tuple[dict, list[str]]:
    power_levels = model["power_levels"]
    meta = _build_settings_meta(power_levels)
    values: dict = {}
    warnings: list[str] = []

    for field in meta:
        key = field["key"]
        if key in BIT_FIELDS:
            addr, bit, width = BIT_FIELDS[key]
            n = _get(raw, addr, bit, width)
            if field["kind"] == "bool":
                values[key] = bool(n)
            else:
                opts = field["options"]
                if n < len(opts):
                    values[key] = opts[n]
                else:
                    values[key] = opts[0]
                    # Older firmware stores 0xFF in some uninitialised bytes.
                    if raw[addr] != 0xFF:
                        warnings.append(f"{field['label']}: unsupported stored value {n}; using {opts[0]!r}")
        elif key == "sync":
            values[key] = not bool(_get(raw, 0xCAA, 6, 1))
        elif key == "brightness":
            raw_val = _get(raw, 0xCA5, 0, 8)
            if raw_val > 4:
                warnings.append(f"Brightness: unexpected stored value {raw_val}; using 1")
                raw_val = 0
            values[key] = str(raw_val + 1)
        elif key == "fmvfo":
            v = bcd_decode(raw[0x1978:0x197C])
            values[key] = round(v / 10.0, 1) if v and 760 <= v <= 1080 else 0.0
        elif key in DTMF_STRINGS:
            addr, length = DTMF_STRINGS[key]
            values[key] = _decode_dtmf_string(raw, addr, length)
        elif key in MESSAGE_FIELDS:
            addr, length = MESSAGE_FIELDS[key]
            values[key] = _decode_message(raw, addr, length)

    # Group code is stored as a hex nibble (0xFF means Off).
    gcode_raw = raw[0x1837]
    if gcode_raw == 0xFF:
        values["gcode"] = "Off"
    elif gcode_raw in (0x00, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F):
        values["gcode"] = {0x00: "", 0x0A: "A", 0x0B: "B", 0x0C: "C", 0x0D: "D", 0x0E: "*", 0x0F: "#"}[gcode_raw]
    else:
        values["gcode"] = ""
        warnings.append(f"Group Code: unexpected stored value 0x{gcode_raw:02X}; using none")

    # VFO A/B fields.
    for side, info in VFO_FIELDS.items():
        base = info["base"]
        key = info["key"]
        rx = decode_freq(raw[base:base + 4])
        values[f"{key}_freq"] = rx if rx is not None else 0.0
        off_raw = raw[info["offset_addr"]:info["offset_addr"] + 4]
        if off_raw == b"\xff\xff\xff\xff":
            off = 0.0
        else:
            off_val = bcd_decode(off_raw)
            off = round(off_val / 100000.0, 5) if off_val is not None else 0.0
        values[f"{key}_offset"] = off
        # Byte 13: pttid:2, special:1, unused:2, bcl:1, unused:2.
        # Byte 14: unused:2, lowpower:2, wide:1, unused:1, dir:2.
        b13 = raw[base + 13]
        b14 = raw[base + 14]
        dir_idx = (b14 >> 6) & 0x03
        if dir_idx >= len(OFFSET_DIR):
            dir_idx = 0
        values[f"{key}_dir"] = OFFSET_DIR[dir_idx]
        pwr_idx = (b14 >> 2) & 0x03
        values[f"{key}_power"] = power_levels[pwr_idx] if pwr_idx < len(power_levels) else power_levels[0]
        values[f"{key}_bw"] = "Narrow" if (b14 & 0x10) else "Wide"
        values[f"{key}_bcl"] = bool(b13 & 0x20)
        values[f"{key}_special"] = bool(b13 & 0x04)

    return values, warnings


def _freq_in_ranges(mhz: float, ranges: list[tuple[float, float]]) -> bool:
    return any(lo <= mhz <= hi for lo, hi in ranges)


def encode_settings(raw: bytearray, values: dict, model: dict) -> None:
    """Apply the settings form to raw EEPROM in place.  Unknown bits survive."""
    power_levels = model["power_levels"]
    meta = _build_settings_meta(power_levels)
    rx_ranges = [(r[0], r[1]) for r in coverage_ranges(model)[0] + coverage_ranges(model)[1] if r[0] is not None]
    rx_ranges += [(0.0, 0.0)]

    # VFO fields first so that range errors mention the right thing.
    for side, info in VFO_FIELDS.items():
        key = info["key"]
        base = info["base"]
        if f"{key}_freq" not in values:
            continue
        try:
            freq = float(values[f"{key}_freq"])
        except (TypeError, ValueError) as exc:
            raise RadioValidationError(f"{side.upper()} RX Frequency must be a number") from exc
        if freq == 0.0:
            raw[base:base + 4] = bcd_encode(0, 4)
        elif not _freq_in_ranges(freq, rx_ranges):
            raise RadioValidationError(
                f"{side.upper()} RX Frequency {freq:.5f} MHz is outside this radio's receive coverage"
            )
        else:
            raw[base:base + 4] = encode_freq(freq)

        try:
            off = float(values.get(f"{key}_offset", 0.0) or 0.0)
        except (TypeError, ValueError) as exc:
            raise RadioValidationError(f"{side.upper()} Offset Frequency must be a number") from exc
        if off < 0 or off > 59.9975:
            raise RadioValidationError(f"{side.upper()} Offset Frequency must be between 0 and 59.9975 MHz")
        off_raw = int(round(off * 100000))
        if off_raw == 0:
            raw[info["offset_addr"]:info["offset_addr"] + 4] = b"\xff\xff\xff\xff"
        else:
            raw[info["offset_addr"]:info["offset_addr"] + 4] = bcd_encode(off_raw, 4)

        dir_text = str(values.get(f"{key}_dir", "Off"))
        if dir_text not in OFFSET_DIR:
            raise RadioValidationError(f"{side.upper()} Offset Direction must be Off, - or +")
        dir_idx = OFFSET_DIR.index(dir_text)
        rx_raw = bcd_decode(raw[base:base + 4]) or 0
        if dir_idx == 1:
            tx_raw = rx_raw - off_raw
            if tx_raw < 0:
                raise RadioValidationError(f"{side.upper()} TX frequency would be negative")
        elif dir_idx == 2:
            tx_raw = rx_raw + off_raw
            if tx_raw > 99999999:
                raise RadioValidationError(f"{side.upper()} TX frequency is too high")
        else:
            tx_raw = rx_raw
        raw[base + 4:base + 8] = bcd_encode(tx_raw, 4)

        pwr_text = str(values.get(f"{key}_power", power_levels[0]))
        if pwr_text not in power_levels:
            raise RadioValidationError(f"{side.upper()} TX Power must be Low or High")
        pwr_idx = power_levels.index(pwr_text)
        bw_text = str(values.get(f"{key}_bw", "Wide"))
        if bw_text not in BANDWIDTH_LIST:
            raise RadioValidationError(f"{side.upper()} Bandwidth must be Wide or Narrow")
        bw_idx = BANDWIDTH_LIST.index(bw_text)
        bcl = 1 if values.get(f"{key}_bcl") in (True, 1, "1", "true", "True") else 0
        special = 1 if values.get(f"{key}_special") in (True, 1, "1", "true", "True") else 0
        raw[base + 13] = (raw[base + 13] & ~0x24 & 0xFF) | (special << 2) | (bcl << 5)
        raw[base + 14] = (
            (raw[base + 14] & ~0xDC & 0xFF)
            | (pwr_idx << 2)
            | (bw_idx << 4)
            | (dir_idx << 6)
        )

    for field in meta:
        key = field["key"]
        if key.startswith(("vfo_a_", "vfo_b_")):
            continue
        if key not in values:
            continue
        value = values[key]

        if key in BIT_FIELDS:
            addr, bit, width = BIT_FIELDS[key]
            _put(raw, addr, bit, width, _select_index(field, value))
        elif key == "sync":
            # The driver presents SYNC as the inverse of the stored sync bit.
            stored = 0 if value in (True, 1, "1", "true", "True", "on", "On") else 1
            _put(raw, 0xCAA, 6, 1, stored)
        elif key == "brightness":
            text = str(value)
            if text not in BRIGHTNESS_LIST:
                raise RadioValidationError("Brightness must be 1, 2, 3, 4 or 5")
            raw[0xCA5] = BRIGHTNESS_LIST.index(text)
        elif key == "fmvfo":
            try:
                mhz = float(value)
            except (TypeError, ValueError) as exc:
                raise RadioValidationError("FM VFO Frequency must be a number") from exc
            if not (76.0 <= mhz <= 108.0):
                raise RadioValidationError("FM VFO Frequency must be between 76.0 and 108.0 MHz")
            raw[0x1978:0x197C] = bcd_encode(int(round(mhz * 10)), 4)
        elif key in DTMF_STRINGS:
            addr, length = DTMF_STRINGS[key]
            _encode_dtmf_string(raw, addr, length, value)
        elif key in MESSAGE_FIELDS:
            addr, length = MESSAGE_FIELDS[key]
            _encode_message(raw, addr, length, value)
        elif key == "gcode":
            text = str(value)
            mapping = {"": 0x00, "Off": 0xFF, "*": 0x0E, "#": 0x0F, "A": 0x0A, "B": 0x0B, "C": 0x0C, "D": 0x0D}
            if text not in mapping:
                raise RadioValidationError("Group Code must be none, Off, *, #, A, B, C or D")
            raw[0x1837] = mapping[text]


# ---------------------------------------------------------------------------
# Channel codec
# ---------------------------------------------------------------------------


def _channel_addr(slot: int) -> int:
    return 0x0008 + 16 * slot


def _name_addr(slot: int) -> int:
    return 0x0D48 + 8 * (slot - 1)


def _is_airband(mhz: float) -> bool:
    return 108.0 <= mhz <= 136.0


def _is_broadcast_fm(mhz: float) -> bool:
    return 76.0 <= mhz < 108.0


def decode_channel(raw: bytes, slot: int, model: dict) -> dict:
    addr = _channel_addr(slot)
    data = raw[addr:addr + 16]
    name_addr = _name_addr(slot)
    name_bytes = raw[name_addr:name_addr + 8]
    name = name_bytes.split(b"\x00", 1)[0].split(b"\xff", 1)[0].decode("ascii", "replace").rstrip()

    rx = decode_freq(data[0:4])
    if data[0] == 0xFF or rx is None:
        return {
            "slot": slot, "empty": True, "rx_mhz": None, "tx_mhz": None, "name": "",
            "rx_tone": "", "tx_tone": "", "mode": "FM", "power": "Low", "skip": False,
            "pttid": "Off", "bcl": False, "freqhop": False,
        }
    tx = decode_freq(data[4:8])
    # Byte 12 is unused; byte 13 holds PTT ID / freq hop / busy lock; byte 14
    # holds power and wide/narrow (see MEM_FORMAT_H3).
    b13, b14 = data[13], data[14]
    wide = bool(b14 & 0x10)
    pwr_idx = (b14 >> 2) & 0x03
    power = model["power_levels"][pwr_idx] if pwr_idx < len(model["power_levels"]) else model["power_levels"][0]
    if _is_airband(rx):
        mode = "AM"
        tx = None  # airband is receive-only on the TD-H3
    elif tx is None:
        mode = "FM" if not wide else "NFM"
    else:
        mode = "FM" if not wide else "NFM"
    pttid_idx = b13 & 0x03
    return {
        "slot": slot,
        "empty": False,
        "rx_mhz": rx,
        "tx_mhz": tx,
        "name": name,
        "rx_tone": decode_tone(data[8:10]),
        "tx_tone": decode_tone(data[10:12]),
        "mode": mode,
        "power": power,
        "skip": not _get_lbit(raw, 0x1928, slot - 1),
        "pttid": ["Off", "BOT", "EOT", "BOTH"][pttid_idx] if pttid_idx < 4 else "Off",
        "bcl": bool(b13 & 0x20),
        "freqhop": bool(b13 & 0x04),
    }


def encode_channel(raw: bytearray, ch: dict, slot: int, model: dict) -> None:
    addr = _channel_addr(slot)
    name_addr = _name_addr(slot)
    channel_index = slot - 1

    if ch.get("empty"):
        raw[addr:addr + 16] = b"\xff" * 16
        # Match the factory layout: unused name slots are erased (0xFF).
        raw[name_addr:name_addr + 8] = b"\xff" * 8
        _put_lbit(raw, 0x1908, channel_index, False)
        _put_lbit(raw, 0x1928, channel_index, False)
        return

    label = f"Channel {slot}"
    try:
        rx = float(ch.get("rx_mhz"))
    except (TypeError, ValueError) as exc:
        raise RadioValidationError(f"{label}: RX frequency is required") from exc

    rx_ranges = [(r[0], r[1]) for r in coverage_ranges(model)[0]]
    tx_ranges = [(r[0], r[1]) for r in coverage_ranges(model)[1]]
    if not _freq_in_ranges(rx, rx_ranges):
        raise RadioValidationError(f"{label}: RX {rx:.5f} MHz is outside this radio's receive coverage")

    tx = ch.get("tx_mhz")
    if tx in ("", None):
        tx = None
    else:
        try:
            tx = float(tx)
        except (TypeError, ValueError) as exc:
            raise RadioValidationError(f"{label}: TX frequency must be a number or blank") from exc
        if _is_airband(rx):
            raise RadioValidationError(f"{label}: airband {rx:.5f} MHz is receive-only; leave TX blank")
        if not _freq_in_ranges(tx, tx_ranges):
            raise RadioValidationError(
                f"{label}: TX {tx:.5f} MHz is outside this radio's transmit coverage. Leave TX blank for receive-only."
            )

    mode = str(ch.get("mode", "FM")).upper()
    if mode not in ("FM", "NFM", "AM"):
        raise RadioValidationError(f"{label}: mode must be FM, NFM or AM")
    if _is_airband(rx):
        mode = "AM"
    elif mode == "AM":
        raise RadioValidationError(f"{label}: AM mode is only valid in the airband (108-136 MHz)")

    name = str(ch.get("name", "") or "")
    if len(name) > 8:
        raise RadioValidationError(f"{label}: name {name!r} is longer than 8 characters")
    bad = [c for c in name if c not in TDH8_CHARSET]
    if bad:
        raise RadioValidationError(f"{label}: name contains unsupported character {bad[0]!r}")
    tone_rx = encode_tone(ch.get("rx_tone", ""))
    tone_tx = encode_tone(ch.get("tx_tone", ""))

    power = str(ch.get("power", model["power_levels"][1]))
    if power not in model["power_levels"]:
        raise RadioValidationError(f"{label}: power must be Low or High")
    power_idx = model["power_levels"].index(power)

    pttid_text = str(ch.get("pttid", "Off"))
    pttid_options = ["Off", "BOT", "EOT", "BOTH"]
    if pttid_text not in pttid_options:
        raise RadioValidationError(f"{label}: PTT ID must be Off, BOT, EOT or BOTH")
    pttid_idx = pttid_options.index(pttid_text)
    bcl = 1 if ch.get("bcl") else 0
    freqhop = 1 if ch.get("freqhop") else 0

    data = bytearray(16)
    data[0:4] = encode_freq(rx)
    data[4:8] = encode_freq(tx)
    data[8:10] = tone_rx
    data[10:12] = tone_tx
    data[12] = 0
    data[13] = pttid_idx | (freqhop << 2) | (bcl << 5)
    # wide bit: 0 = Wide (FM), 1 = Narrow (NFM/AM)
    wide = 0 if mode == "FM" else 1
    data[14] = (power_idx << 2) | (wide << 4)
    data[15] = 0
    raw[addr:addr + 16] = data

    raw[name_addr:name_addr + 8] = name.encode("ascii") + b"\x00" * (8 - len(name))
    _put_lbit(raw, 0x1908, channel_index, True)
    _put_lbit(raw, 0x1928, channel_index, not bool(ch.get("skip")))


# ---------------------------------------------------------------------------
# FM broadcast presets
# ---------------------------------------------------------------------------


def decode_fm(raw: bytes, model: dict) -> dict:
    count = model["fm_presets"]
    presets: list[float | None] = []
    for i in range(count):
        val = bcd_decode(raw[0x0CD8 + 4 * i:0x0CDC + 4 * i])
        used = _get_lbit(raw, 0x1948, i)
        if used and val is not None and 760 <= val <= 1080:
            presets.append(round(val / 10.0, 1))
        else:
            presets.append(None)
    vfo_val = bcd_decode(raw[0x1978:0x197C])
    vfo = round(vfo_val / 10.0, 1) if vfo_val is not None and 760 <= vfo_val <= 1080 else 0.0
    return {"presets": presets, "slot_count": count, "vfo": vfo}


def encode_fm(raw: bytearray, fm: dict, model: dict) -> None:
    count = model["fm_presets"]
    presets = fm.get("presets") or []
    if len(presets) > count:
        raise RadioValidationError(f"This radio has only {count} FM presets, but {len(presets)} were supplied")
    presets = list(presets) + [None] * (count - len(presets))
    for i in range(count):
        value = presets[i]
        if value in (None, "", 0, 0.0, "0", "None"):
            raw[0x0CD8 + 4 * i:0x0CDC + 4 * i] = bcd_encode(0, 4)
            _put_lbit(raw, 0x1948, i, False)
            continue
        try:
            mhz = float(value)
        except (TypeError, ValueError) as exc:
            raise RadioValidationError(f"FM preset {i + 1}: {value!r} is not a frequency") from exc
        tenths = int(round(mhz * 10))
        if not (760 <= tenths <= 1080):
            raise RadioValidationError(f"FM preset {i + 1}: {mhz} MHz must be between 76.0 and 108.0")
        raw[0x0CD8 + 4 * i:0x0CDC + 4 * i] = bcd_encode(tenths, 4)
        _put_lbit(raw, 0x1948, i, True)


# ---------------------------------------------------------------------------
# Coverage
# ---------------------------------------------------------------------------


def coverage_ranges(model: dict, tx220: bool | None = None) -> tuple[list[tuple], list[tuple]]:
    """Return (rx_ranges, tx_ranges), each (start_mhz, end_mhz, label)."""
    key = model["key"]
    if tx220 is None:
        tx220 = bool(model.get("default_tx220", False))
    if key == "h3":
        rx = [
            (18.0, 108.0, "FM / broadcast RX"),
            (108.0, 136.0, "Airband AM RX"),
            (136.0, 600.0, "VHF / UHF RX and TX"),
        ]
        tx = [(136.0, 600.0, "Unlocked TX range")]
        notes = [
            "Unlocked TD-H3: the driver reports TX from 136 to 600 MHz. Stay inside the bands you are legally licensed to use.",
        ]
    elif key == "h3-ham":
        rx = [
            (18.0, 108.0, "Low VHF / broadcast RX"),
            (108.0, 136.0, "Airband AM RX"),
            (136.0, 174.0, "2 m RX and TX"),
            (174.0, 400.0, "RX only"),
            (400.0, 470.0, "70 cm RX and TX"),
            (470.0, 600.0, "RX only"),
        ]
        tx = [(144.0, 149.0, "2 m TX"), (420.0, 451.0, "70 cm TX")]
        if tx220:
            tx.append((222.0, 225.0, "1.25 m TX (TX 220 enabled)"))
        notes = [
            "HAM variant: TX is limited to 144-149 MHz and 420-451 MHz. 222-225 MHz is added when 'TX on 222-225 MHz' is enabled.",
            "Airband and broadcast FM are receive-only.",
        ]
    else:  # h3-gmrs
        rx = [
            (18.0, 108.0, "Low VHF / broadcast RX"),
            (108.0, 136.0, "Airband AM RX"),
            (136.0, 175.0, "VHF RX and TX"),
            (175.0, 400.0, "RX only"),
            (400.0, 521.0, "UHF RX and TX"),
            (521.0, 600.0, "RX only"),
        ]
        tx = [(136.0, 175.0, "VHF TX (driver range)"), (400.0, 521.0, "UHF TX (driver range)")]
        notes = [
            "GMRS variant: the driver restricts channels 31-54 to GMRS frequencies (simplex or +5 MHz).",
            "A GMRS license is required for GMRS transmit in the United States.",
        ]
    return rx, tx


def build_coverage(model: dict, tx220: bool | None = None) -> dict:
    rx, tx = coverage_ranges(model, tx220)
    key = model["key"]
    # Merge adjacent RX sub-bands into true coverage spans, but keep labels for display.
    tx_spans = []
    for lo, hi, label in tx:
        if lo == 136.0 and key == "h3":
            label = "136-600 MHz (unlocked firmware range)"
        tx_spans.append({"start": lo, "end": hi, "label": label})
    return {
        "rx": [{"start": lo, "end": hi, "label": label} for lo, hi, label in rx],
        "tx": tx_spans,
        "rx_total": {"start": 18.0, "end": 600.0},
        "fm_broadcast": {
            "start": 76.0,
            "end": 108.0,
            "mode": "RX only",
            "presets": model["fm_presets"],
            "note": "Separate broadcast FM receiver. It does not transmit.",
        },
        "channels": model["channels"],
        "fm_presets": model["fm_presets"],
        "power_levels": model["power_levels"],
        "power_watts": model.get("power_watts", {}),
        "notes": {
            "h3": ["Unlocked TD-H3: the driver reports TX from 136 to 600 MHz. Stay inside the bands you are legally licensed to use."],
            "h3-ham": [
                "HAM variant: TX is limited to 144-149 MHz and 420-451 MHz. 222-225 MHz is added when 'TX on 222-225 MHz' is enabled.",
                "Airband and broadcast FM are receive-only.",
            ],
            "h3-gmrs": [
                "GMRS variant: the driver restricts channels 31-54 to GMRS frequencies (simplex or +5 MHz).",
                "A GMRS license is required for GMRS transmit in the United States.",
            ],
        }[key],
    }


# ---------------------------------------------------------------------------
# Full-state decode / encode
# ---------------------------------------------------------------------------


def _firmware_from_raw(raw: bytes) -> tuple[str, str]:
    data = raw[0x1B40:0x1B46]
    text = "".join(chr(b) if 0x20 <= b <= 0x7E else "." for b in data).strip(".")
    return text, data.hex()


def identity_info(port: str, ident: bytes, model: dict) -> dict:
    """Details known from a handshake alone; no memory is read."""
    info = {
        "port": port,
        "baud": BAUD_RATE,
        "ident_hex": ident.hex(),
        "model": model["name"],
        "variant": model["variant"],
        "key": model["key"],
        "channels": model["channels"],
        "name_length": int(model.get("name_length", 8) or 8),
        "modes": list(model.get("modes", ["FM", "NFM", "AM"])),
        "fm_presets": model["fm_presets"],
        "power_levels": model["power_levels"],
        "power_watts": model.get("power_watts", {}),
        "coverage": build_coverage(model),
        "protocol": "TIDRADIO TD-H3 stock clone protocol, 38400 8N1, 32-byte blocks",
        "driver": model.get("driver", "td-h3"),
    }
    if model.get("model_file"):
        info["model_file"] = model["model_file"]
    if model.get("model_id"):
        info["model_id"] = model["model_id"]
    return info


def radio_info(port: str, ident: bytes, model: dict, raw: bytes, settings: dict | None = None) -> dict:
    fw_text, fw_hex = _firmware_from_raw(raw)
    tx220 = bool(settings.get("tx220")) if settings else False
    info = identity_info(port, ident, model)
    info.update({
        "firmware": fw_text or "(not reported)",
        "firmware_hex": fw_hex,
        "coverage": build_coverage(model, tx220),
    })
    return info


def decode_state(raw: bytes, model: dict, port: str, ident: bytes) -> dict:
    if len(raw) != MEMSIZE:
        raise RadioValidationError("Internal error: EEPROM image must be 8192 bytes")
    img = b"\x00" * IMAGE_PREFIX + bytes(raw)
    channels = [decode_channel(img, slot, model) for slot in range(1, model["channels"] + 1)]
    settings, warnings = decode_settings(img, model)
    fm = decode_fm(img, model)
    info = radio_info(port, ident, model, raw, settings)
    meta = _build_settings_meta(model["power_levels"])
    defs = []
    for field in meta:
        item = dict(field)
        item["value"] = settings.get(field["key"])
        defs.append(item)
    return {
        "radio": info,
        "channels": channels,
        "settings": settings,
        "setting_defs": defs,
        "fm": fm,
        "warnings": warnings,
    }


def encode_state(baseline: bytes, state: dict, model: dict) -> bytearray:
    """Encode an edited state over the baseline EEPROM image."""
    if len(baseline) != MEMSIZE:
        raise RadioValidationError("Internal error: EEPROM image must be 8192 bytes")
    raw = bytearray(IMAGE_PREFIX) + bytearray(baseline)

    channels = state.get("channels")
    if channels is None:
        raise RadioValidationError("Channel list is missing")
    by_slot = {int(c.get("slot", 0)): c for c in channels}
    for slot in range(1, model["channels"] + 1):
        ch = by_slot.get(slot)
        if ch is None:
            raise RadioValidationError(f"Channel {slot} is missing from the edited list")
        encode_channel(raw, ch, slot, model)

    if state.get("settings") is not None:
        encode_settings(raw, state["settings"], model)

    if state.get("fm") is not None:
        encode_fm(raw, state["fm"], model)

    out = raw[IMAGE_PREFIX:]
    if len(out) != MEMSIZE:
        raise RadioValidationError("Internal error: encoded EEPROM image must be 8192 bytes")
    return out


def default_message() -> str:
    return "Radio-Active backend ready"
