"""Start the Radio-Active HTTP server inside the Android app (Chaquopy).

MainActivity copies the assets to the app's private files directory, then calls
``start``.  The server listens on loopback only and the WebView shows it.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

_server = None
_port = 0
_lock = threading.Lock()


def start(
    root_dir: str,
    static_dir: str,
    data_dir: str,
    models_dir: str,
    bundled_models_dir: str = "",
    bundled_chirp_dir: str = "",
    preferred_port: int = 8765,
) -> int:
    global _server, _port
    with _lock:
        if _server is not None:
            return _port
        root = Path(root_dir).resolve()
        models_path = Path(models_dir).resolve()
        models_path.mkdir(parents=True, exist_ok=True)
        env = {
            "RADIO_ACTIVE_ANDROID": "1",
            "RADIO_ACTIVE_ROOT": str(root),
            "RADIO_ACTIVE_STATIC_DIR": str(Path(static_dir).resolve()),
            "RADIO_ACTIVE_DATA_DIR": str(Path(data_dir).resolve()),
            "RADIO_ACTIVE_MODELS_DIR": str(models_path),
            "RADIO_ACTIVE_BACKUP_DIR": str(root / "backups"),
            "RADIO_ACTIVE_CACHE_DIR": str(root / "cache"),
            "RADIO_ACTIVE_NO_UPDATE": "1",
        }
        if bundled_models_dir:
            env["RADIO_ACTIVE_BUNDLED_MODELS_DIR"] = str(Path(bundled_models_dir).resolve())
        if bundled_chirp_dir:
            env["RADIO_ACTIVE_BUNDLED_CHIRP_DIR"] = str(Path(bundled_chirp_dir).resolve())
        os.environ.update(env)

        from werkzeug.serving import make_server

        import app as radio_app

        # Importing app reads the path and platform overrides above.  The
        # Android app has no demo mode.  CHIRP drivers come from the bundled
        # vendor/chirp copy in the APK.
        flask_app = radio_app.create_app(demo=False)
        server = None
        last_error: Exception | None = None
        port = int(preferred_port)
        for candidate in range(port, port + 20):
            try:
                server = make_server("127.0.0.1", candidate, flask_app, threaded=True)
                port = candidate
                break
            except OSError as exc:
                last_error = exc
        if server is None:
            raise RuntimeError(f"Could not start the local server: {last_error}")
        server.daemon_threads = True
        _server = server
        _port = port
        threading.Thread(
            target=server.serve_forever,
            name="radio-active-http",
            daemon=True,
        ).start()
        return _port
