"""Cross-platform launcher for JewelDesk (safe under Windows pythonw.exe).

Handles:
- Redirecting stdout/stderr to logs/server_stdio.log when no console is attached
  (prevents silent crashes under pythonw.exe on Windows).
- Single-instance detection against /health (bypassing system proxies).
- Waiting until /health responds 200 OK before opening the default browser
  (prevents ERR_CONNECTION_REFUSED on slow/cold starts).
- Clear popup error reporting on Windows when running without a console.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
try:
    os.chdir(BASE_DIR)
except OSError:
    pass


def _is_windowless() -> bool:
    return sys.stdout is None or sys.stderr is None


def _ensure_stdio_streams(logs_dir: Path) -> None:
    """Ensure sys.stdout and sys.stderr are writable streams under pythonw.exe."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        stdio_log = logs_dir / "server_stdio.log"
        stream = open(stdio_log, "a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def _show_error(title: str, message: str, force_popup: bool = False) -> None:
    """Display an error popup on Windows (when windowless or requested) and print to stderr."""
    if sys.stderr is not None:
        try:
            sys.stderr.write(f"\n[{title}] {message}\n")
            sys.stderr.flush()
        except Exception:
            pass
    if sys.platform == "win32" and (force_popup or _is_windowless()):
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)  # MB_ICONERROR
        except Exception:
            pass


def _log_fatal(logs_dir: Path, message: str) -> None:
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        log_file = logs_dir / "jeweldesk.log"
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(log_file, "a", encoding="utf-8", errors="replace") as fh:
            fh.write(f"{timestamp} [CRITICAL] {message}\n")
    except Exception:
        pass


def _is_jeweldesk_running(url: str, timeout: float = 1.0) -> bool:
    """Check /health directly, ignoring system/environment HTTP proxies."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{url}/health", timeout=timeout) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return data.get("status") == "ok" and data.get("app") == "JewelDesk"
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _is_port_in_use(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _open_browser_when_ready(
    url: str,
    stop_event: threading.Event,
    timeout_seconds: float = 25.0,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while not stop_event.is_set() and time.monotonic() < deadline:
        if _is_jeweldesk_running(url, timeout=1.0):
            try:
                webbrowser.open(url, new=2)
            except Exception:
                pass
            return
        stop_event.wait(0.25)


def main() -> int:
    windowless = _is_windowless()
    no_browser = "--no-browser" in sys.argv
    logs_dir = BASE_DIR / "logs"

    _ensure_stdio_streams(logs_dir)

    try:
        from config import HOST, LOGS_DIR, PORT, ensure_directories
    except Exception as exc:
        tb = traceback.format_exc()
        _log_fatal(logs_dir, f"Failed to load config:\n{tb}")
        _show_error(
            "JewelDesk — Startup Error",
            f"JewelDesk could not load its configuration:\n{exc}\n\n"
            f"Check logs\\jeweldesk.log inside:\n{BASE_DIR}",
            force_popup=windowless,
        )
        return 1

    ensure_directories()
    url = f"http://{HOST}:{PORT}"

    # If JewelDesk is already running, just open the browser and exit cleanly.
    if _is_jeweldesk_running(url, timeout=1.0):
        if not no_browser:
            webbrowser.open(url, new=2)
        return 0

    # If something else is bound to the port, report it clearly instead of crashing silently.
    if _is_port_in_use(HOST, PORT):
        msg = (
            f"Port {PORT} is already in use by another program.\n\n"
            f"Close that program or set JEWELDESK_PORT to another port (for example 5002), "
            f"then launch JewelDesk again."
        )
        _log_fatal(LOGS_DIR, msg.replace("\n", " "))
        _show_error("JewelDesk — Port In Use", msg, force_popup=windowless)
        return 1

    stop_event = threading.Event()
    try:
        from app import app

        if not no_browser:
            waiter = threading.Thread(
                target=_open_browser_when_ready,
                args=(url, stop_event),
                daemon=True,
            )
            waiter.start()

        app.logger.info("Starting JewelDesk server at %s (windowless=%s)", url, windowless)
        app.run(host=HOST, port=PORT, debug=False, use_reloader=False)
        return 0
    except Exception as exc:
        stop_event.set()
        tb = traceback.format_exc()
        _log_fatal(LOGS_DIR, f"Server failed to start:\n{tb}")
        logging.shutdown()
        _show_error(
            "JewelDesk — Startup Error",
            f"JewelDesk could not start:\n{exc}\n\n"
            f"Please check logs\\jeweldesk.log inside:\n{BASE_DIR}",
            force_popup=windowless,
        )
        return 1
    finally:
        stop_event.set()


if __name__ == "__main__":
    raise SystemExit(main())
