"""Android USB-serial bridge for TD-H3 radios (Chaquopy only).

On Android the app cannot open ``/dev/ttyUSB*``.  This module calls the small
Java CH340/CH341 USB-host bridge in the APK and gives the TD-H3 driver the same
small serial interface that pyserial gives it on Linux.  On Linux the Android
bridge is not present, so ``list_ports`` returns an empty list and nothing
changes.
"""

from __future__ import annotations

import base64
import os
import threading

ANDROID_PORT = "android-usb"
_CANCEL = threading.Event()


def begin_operation() -> None:
    _CANCEL.clear()


def end_operation() -> None:
    _CANCEL.clear()


def cancel_operation() -> None:
    _CANCEL.set()


def is_cancelled() -> bool:
    return _CANCEL.is_set()


def _check_cancel() -> None:
    if _CANCEL.is_set():
        raise AndroidSerialError("Cancelled.")


class AndroidSerialError(Exception):
    """The Android USB serial cable could not be opened or used."""


def _android_enabled() -> bool:
    return os.environ.get("RADIO_ACTIVE_ANDROID") == "1"


def _bridge():
    if not _android_enabled():
        return None
    try:
        from com.n4zxi.radioactive import UsbSerialBridge
    except Exception:
        return None
    return UsbSerialBridge


def is_android_port(port: str) -> bool:
    return _android_enabled() and port == ANDROID_PORT


def list_ports() -> list[dict]:
    """Return the Android cable as a port when a supported USB device is attached."""
    bridge = _bridge()
    if bridge is None:
        return []
    try:
        if not bridge.hasDevice():
            return []
        vid_pid = str(bridge.deviceVidPid() or "").strip().lower()
        if ":" in vid_pid:
            vid, pid = vid_pid.split(":", 1)
        else:
            vid, pid = "1a86", "7523"
        return [
            {
                "device": ANDROID_PORT,
                "description": str(bridge.deviceLabel() or "Android USB OTG (CH340/CH341)"),
                "vid": vid,
                "pid": pid,
                "hwid": f"usb:{vid}:{pid}",
            }
        ]
    except Exception:
        return []


class AndroidSerial:
    """Minimal pyserial-like wrapper around the Java USB bridge."""

    def __init__(self, bridge, timeout: float = 0.25, write_timeout: float = 1.5):
        self._bridge = bridge
        self.timeout = timeout
        self.write_timeout = write_timeout
        self.is_open = True
        self._pending = bytearray()

    def _ensure_open(self) -> None:
        if not self.is_open:
            raise AndroidSerialError("Android USB serial port is closed.")

    def inWaiting(self) -> int:
        """Return the number of bytes waiting to be read (pyserial API)."""
        self._ensure_open()
        _check_cancel()
        if self._pending:
            return len(self._pending)
        try:
            encoded = self._bridge.readBase64(0, 64)
        except Exception as exc:
            raise AndroidSerialError(f"USB read failed: {exc}") from exc
        if encoded:
            self._pending.extend(base64.b64decode(str(encoded)))
        return len(self._pending)

    def read(self, size: int = 1) -> bytes:
        self._ensure_open()
        _check_cancel()
        if size <= 0:
            return b""
        if self._pending:
            take = min(size, len(self._pending))
            data = bytes(self._pending[:take])
            del self._pending[:take]
            return data
        try:
            encoded = self._bridge.readBase64(int(max(0.0, float(self.timeout)) * 1000), int(size))
        except Exception as exc:
            raise AndroidSerialError(f"USB read failed: {exc}") from exc
        if not encoded:
            return b""
        return base64.b64decode(str(encoded))

    def write(self, data) -> int:
        self._ensure_open()
        _check_cancel()
        data = bytes(data)
        if not data:
            return 0
        try:
            written = int(
                self._bridge.writeBase64(
                    base64.b64encode(data).decode("ascii"),
                    int(max(0.1, float(self.write_timeout)) * 1000),
                )
            )
        except Exception as exc:
            raise AndroidSerialError(f"USB write failed: {exc}") from exc
        if written != len(data):
            detail = ""
            try:
                detail = str(self._bridge.lastError() or "")
            except Exception:
                pass
            raise AndroidSerialError(detail or "USB write failed.")
        return written

    def flush(self) -> None:
        # bulkTransfer writes are synchronous, so there is nothing left to flush.
        return None

    def reset_input_buffer(self) -> None:
        self._ensure_open()
        self._pending.clear()
        try:
            self._bridge.flushInput()
        except Exception as exc:
            raise AndroidSerialError(f"USB input flush failed: {exc}") from exc

    def close(self) -> None:
        if not self.is_open:
            return
        self.is_open = False
        try:
            self._bridge.close()
        except Exception:
            pass


def open_port(
    port: str,
    baudrate: int,
    timeout: float = 0.25,
    write_timeout: float = 1.5,
) -> AndroidSerial:
    """Open the attached CH340 cable.  May show the Android USB permission dialog."""
    if not is_android_port(port):
        raise AndroidSerialError(f"Not an Android USB serial port: {port}")
    bridge = _bridge()
    if bridge is None:
        raise AndroidSerialError("Android USB serial bridge is not available.")
    try:
        error = str(bridge.open(int(baudrate)) or "")
    except Exception as exc:
        raise AndroidSerialError(f"Could not open the Android USB cable: {exc}") from exc
    if error:
        raise AndroidSerialError(error)
    return AndroidSerial(bridge, timeout=timeout, write_timeout=write_timeout)
