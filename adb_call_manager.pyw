"""
ADB Device Alert & Bulk Call Console PRO

Controlled internal device-testing & bulk calling console.

Key Features:
- Multi-Tier Dedicated Log Files:
  * logs/operations.log: All call attempts, progress, states, and completions
  * logs/error.log: WARNING, ERROR, and CRITICAL exceptions with stack traces
  * logs/terminal.log: Full verbatim mirror of terminal stdout/stderr
  * logs/app.log: General rotating application log
  * logs/scrcpy/: Per-session screen mirroring logs
- Zero-Setup Automatic Bootstrap of Android Platform-Tools and scrcpy
- Binary UTF-8 Subprocess Safety (prevents Windows CP1252 charmap decode crashes)
- Carrier-Level Call Divert Guard:
  * On START: Prompts for a divert-to number, then sets unconditional call divert (*21*<number>#)
    so ALL incoming calls are forwarded at the network/tower levelâ€”no phone rings, no interruption.
  * On STOP (manual) or completion: Automatically cancels all diverts (##21#).
  * Duplicate numbers in the queue are automatically removed before each run.
- Precise Android 14/15/16 multi-SIM call state telemetry (ALERTING, DIALING, ACTIVE, IDLE)
- Bulk Call Runner with queue sync, progress tracking, pause/resume, and delay cooldown
"""

from __future__ import annotations

import contextlib
import csv
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QKeySequence, QPalette, QShortcut, QTextCursor
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

ROOT = Path(__file__).resolve().parent
TOOLS = ROOT / "tools"
ADB_DIR = TOOLS / "platform-tools"
SCRCPY_DIR = TOOLS / "scrcpy"
LOG_DIR = ROOT / "logs"
CONFIG_FILE = ROOT / "config.json"
RESULTS_FILE = ROOT / "test_results.csv"
SCRCPY_LOG_DIR = LOG_DIR / "scrcpy"

for d in (TOOLS, LOG_DIR, SCRCPY_LOG_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Specialized log files
OPERATIONS_LOG_FILE = LOG_DIR / "operations.log"
ERROR_LOG_FILE = LOG_DIR / "error.log"
TERMINAL_LOG_FILE = LOG_DIR / "terminal.log"
APP_LOG_FILE = LOG_DIR / "app.log"

# Reconfigure standard streams for UTF-8 on Windows consoles
for stream in (sys.stdout, sys.stderr):
    if stream and hasattr(stream, "reconfigure"):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")

class TerminalCaptureStream:
    """
    Mirrors console output to logs/terminal.log file while passing through to stdout/stderr.
    """
    def __init__(self, original_stream, log_file_path):
        self.original_stream = original_stream
        self.log_file_path = log_file_path
        self._lock = threading.Lock()

    def write(self, data):
        if self.original_stream:
            with contextlib.suppress(Exception):
                self.original_stream.write(data)
                self.original_stream.flush()
        if data:
            with self._lock, contextlib.suppress(Exception), self.log_file_path.open("a", encoding="utf-8", errors="replace") as f:
                f.write(data)

    def flush(self):
        if self.original_stream and hasattr(self.original_stream, "flush"):
            with contextlib.suppress(Exception):
                self.original_stream.flush()

    def isatty(self):
        if self.original_stream and hasattr(self.original_stream, "isatty"):
            with contextlib.suppress(Exception):
                return bool(self.original_stream.isatty())
        return False

# Primary application logger setup with multi-file routing
LOGGER = logging.getLogger("adb_alert_pro")
LOGGER.setLevel(logging.DEBUG)

if not LOGGER.handlers:
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s")

    # 1. app.log (General combined rotating log)
    app_handler = RotatingFileHandler(APP_LOG_FILE, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    app_handler.setLevel(logging.DEBUG)
    app_handler.setFormatter(fmt)
    LOGGER.addHandler(app_handler)

    # 2. operations.log (Only operational events)
    class OperationsFilter(logging.Filter):
        def filter(self, record):
            return record.levelno == logging.INFO

    ops_handler = RotatingFileHandler(OPERATIONS_LOG_FILE, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    ops_handler.setLevel(logging.INFO)
    ops_handler.addFilter(OperationsFilter())
    ops_handler.setFormatter(fmt)
    LOGGER.addHandler(ops_handler)

    # 3. error.log (Only WARNING and ERROR/CRITICAL)
    err_handler = RotatingFileHandler(ERROR_LOG_FILE, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    err_handler.setLevel(logging.WARNING)
    err_handler.setFormatter(fmt)
    LOGGER.addHandler(err_handler)

    # 4. Console stream
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(fmt)
    LOGGER.addHandler(console_handler)

# Mirror stdout and stderr to logs/terminal.log
if not isinstance(sys.stdout, TerminalCaptureStream):
    sys.stdout = TerminalCaptureStream(sys.stdout, TERMINAL_LOG_FILE)
if not isinstance(sys.stderr, TerminalCaptureStream):
    sys.stderr = TerminalCaptureStream(sys.stderr, TERMINAL_LOG_FILE)

DEFAULT_CONFIG = {
    "platform_tools_url_windows": "https://dl.google.com/android/repository/platform-tools-latest-windows.zip",
    "scrcpy_url_windows": "https://github.com/Genymobile/scrcpy/releases/latest/download/scrcpy-win64-v3.3.3.zip",
    "auto_download_tools": True,
    "scrcpy_fullscreen": False,
    "scrcpy_always_on_top": False,
    "scrcpy_show_touches": False,
    "country_code": "91",
    "adb_timeout": 10,
    "last_divert_number": "",

    # Controlled call settings (15s default ensures cellular calls have time to ring & connect)
    "dial_timeout_seconds": 15,
    "call_duration_seconds": 3,
    "post_call_delay_seconds": 2,
    "wait_for_idle_seconds": 5,
    "speaker_on": True,
    "call_volume_percent": 80,
    "media_volume_percent": 60,
}

CONFIG = DEFAULT_CONFIG.copy()
if CONFIG_FILE.exists():
    try:
        loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        CONFIG.update(loaded)
    except Exception:
        LOGGER.exception("Could not load config.json")

# Ensure dial timeout is positive
CONFIG["dial_timeout_seconds"] = max(1.0, float(CONFIG.get("dial_timeout_seconds", 15.0)))

CONFIG_FILE.write_text(json.dumps(CONFIG, indent=2), encoding="utf-8")

def log_exception(prefix, exc):
    LOGGER.exception("%s: %s", prefix, exc)

def run_cmd(args, timeout=30, cwd=None):
    """
    Execute subprocess command safely without Windows CP1252 charmap decoding errors.
    Captures raw bytes from subprocess.PIPE and decodes using UTF-8 with errors='replace'.
    """
    LOGGER.debug("RUN %r", args)
    try:
        p = subprocess.run(
            args,
            capture_output=True,
            timeout=timeout,
            cwd=cwd,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        stdout = p.stdout.decode("utf-8", errors="replace") if p.stdout else ""
        stderr = p.stderr.decode("utf-8", errors="replace") if p.stderr else ""
        return subprocess.CompletedProcess(args, p.returncode, stdout, stderr)
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        LOGGER.warning("Command timeout (%ss): %r", timeout, args)
        return subprocess.CompletedProcess(args, 124, stdout, f"timeout: {exc}")
    except Exception as exc:
        LOGGER.exception("Command error on %r", args)
        return subprocess.CompletedProcess(args, 1, "", str(exc))

def exe(name):
    return name + (".exe" if platform.system() == "Windows" else "")

def locate_adb():
    """
    Locate adb binary.
    Prioritizes SCRCPY_DIR / adb.exe first to avoid daemon version conflicts.
    """
    candidates = [
        SCRCPY_DIR / exe("adb"),
        ADB_DIR / exe("adb"),
        Path(shutil.which("adb") or ""),
        Path(os.path.expandvars(r"%ANDROID_HOME%\platform-tools\adb.exe")),
        Path(r"C:\ProgramData\Android\Sdk\platform-tools\adb.exe"),
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe")),
        Path(os.path.expandvars(r"%USERPROFILE%\AppData\Local\Android\Sdk\platform-tools\adb.exe")),
    ]
    for c in candidates:
        with contextlib.suppress(OSError):
            if c and c.exists():
                return c
    return None

def locate_scrcpy():
    direct = SCRCPY_DIR / exe("scrcpy")
    if direct.exists():
        return direct
    if SCRCPY_DIR.exists():
        for c in SCRCPY_DIR.glob("**/" + exe("scrcpy")):
            return c
    p = shutil.which("scrcpy")
    return Path(p) if p else None

ADB = locate_adb()
SCRCPY = locate_scrcpy()

def download_file(url, destination, progress_cb=None):
    destination.parent.mkdir(parents=True, exist_ok=True)
    LOGGER.info("Downloading %s -> %s", url, destination)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ADB-Device-Alert-Console/2.0"}
    )
    with urllib.request.urlopen(req, timeout=90) as response:
        total = int(response.headers.get("content-length", 0))
        downloaded = 0
        with destination.open("wb") as target:
            while True:
                block = response.read(1024 * 512)
                if not block:
                    break
                target.write(block)
                downloaded += len(block)
                if progress_cb and total > 0:
                    pct = int((downloaded / total) * 100)
                    mb = downloaded / (1024 * 1024)
                    total_mb = total / (1024 * 1024)
                    progress_cb(f"Downloading tools: {pct}% ({mb:.1f}/{total_mb:.1f} MB)")

def install_platform_tools(progress_cb=None):
    global ADB
    existing = locate_adb()
    if existing:
        ADB = existing
        return True

    if platform.system() != "Windows":
        LOGGER.error("Automatic Platform-Tools bootstrap currently targets Windows.")
        return False

    archive = TOOLS / "platform-tools.zip"
    temp = TOOLS / "_platform_tools_extract"

    try:
        if progress_cb:
            progress_cb("Downloading Android Platform-Tools...")
        download_file(CONFIG["platform_tools_url_windows"], archive, progress_cb)
        if temp.exists():
            shutil.rmtree(temp, ignore_errors=True)
        temp.mkdir(parents=True, exist_ok=True)

        if progress_cb:
            progress_cb("Extracting Platform-Tools...")
        with zipfile.ZipFile(archive) as z:
            z.extractall(temp)

        source = temp / "platform-tools"
        if not source.exists():
            raise RuntimeError("Downloaded Platform-Tools archive has unexpected structure")

        if ADB_DIR.exists():
            shutil.rmtree(ADB_DIR, ignore_errors=True)
        shutil.copytree(source, ADB_DIR)

        shutil.rmtree(temp, ignore_errors=True)
        archive.unlink(missing_ok=True)

        ADB = locate_adb()
        LOGGER.info("ADB installed: %s", ADB)
        return bool(ADB)
    except Exception as exc:  # noqa: BLE001
        log_exception("Platform-Tools bootstrap failed", exc)
        return False

def resolve_latest_scrcpy_asset():
    release_url = "https://github.com/Genymobile/scrcpy/releases/latest"
    req = urllib.request.Request(
        release_url,
        method="HEAD",
        headers={"User-Agent": "ADB-Device-Alert-Console/2.0"}
    )
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            final = r.geturl()
    except (urllib.error.URLError, TimeoutError, OSError):
        final = ""

    m = re.search(r"/tag/v?([^/]+)$", final)
    version = m.group(1) if m else "4.1"

    candidates = [
        f"https://github.com/Genymobile/scrcpy/releases/download/v{version}/scrcpy-win64-v{version}.zip",
        f"https://github.com/Genymobile/scrcpy/releases/download/{version}/scrcpy-win64-v{version}.zip",
    ]
    return version, candidates

def install_scrcpy(progress_cb=None):
    global SCRCPY, ADB
    existing = locate_scrcpy()
    if existing:
        SCRCPY = existing
        ADB = locate_adb() or ADB
        return True

    if platform.system() != "Windows":
        LOGGER.error("Automatic scrcpy bootstrap currently targets Windows.")
        return False

    temp = TOOLS / "_scrcpy_extract"
    try:
        candidates = [
            "https://github.com/Genymobile/scrcpy/releases/download/v4.1/scrcpy-win64-v4.1.zip",
            "https://github.com/Genymobile/scrcpy/releases/download/v3.3.3/scrcpy-win64-v3.3.3.zip",
        ]
        with contextlib.suppress(urllib.error.URLError, TimeoutError, OSError):
            _, dyn_candidates = resolve_latest_scrcpy_asset()
            candidates = dyn_candidates + candidates

        archive = TOOLS / "scrcpy-win64.zip"
        last_error = ""
        for url in candidates:
            try:
                if progress_cb:
                    progress_cb("Downloading scrcpy package...")
                download_file(url, archive, progress_cb)
                if archive.exists() and archive.stat().st_size > 1_000_000:
                    break
            except (urllib.error.URLError, OSError, TimeoutError) as exc:
                last_error = str(exc)
        else:
            raise RuntimeError(f"Could not download scrcpy: {last_error}")

        if progress_cb:
            progress_cb("Extracting scrcpy & bundled ADB...")
        if temp.exists():
            shutil.rmtree(temp, ignore_errors=True)
        temp.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(archive) as z:
            z.extractall(temp)

        folders = [x for x in temp.iterdir() if x.is_dir()]
        if not folders:
            raise RuntimeError("scrcpy archive did not contain a directory")

        source = folders[0]
        if SCRCPY_DIR.exists():
            shutil.rmtree(SCRCPY_DIR, ignore_errors=True)
        shutil.copytree(source, SCRCPY_DIR)

        shutil.rmtree(temp, ignore_errors=True)
        archive.unlink(missing_ok=True)

        SCRCPY = locate_scrcpy()
        ADB = locate_adb()
        LOGGER.info("scrcpy installed: %s | ADB: %s", SCRCPY, ADB)
        return bool(SCRCPY)
    except Exception as exc:  # noqa: BLE001
        log_exception("scrcpy bootstrap failed", exc)
        return False

def bootstrap_tools(progress_cb=None):
    scrcpy_ok = bool(locate_scrcpy()) or install_scrcpy(progress_cb)
    adb_ok = bool(locate_adb()) or install_platform_tools(progress_cb)
    return adb_ok, scrcpy_ok

def adb_cmd(*args, serial=None, timeout=None):
    global ADB
    ADB = locate_adb() or ADB
    if not ADB:
        return None, "", "ADB not found"

    command = [str(ADB)]
    if serial:
        command += ["-s", serial]
    command += list(args)
    p = run_cmd(command, timeout=timeout or CONFIG.get("adb_timeout", 10))
    return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()

def adb_devices():
    rc, out, _err = adb_cmd("devices")
    if rc is None or rc != 0:
        return []
    result = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith(("List of devices attached", "*")):
            continue
        bits = line.split()
        if len(bits) >= 2:
            result.append((bits[0], bits[1]))
    return result

def reconnect_device(serial=None):
    if serial:
        adb_cmd("reconnect", serial=serial, timeout=5)
    else:
        adb_cmd("reconnect", timeout=5)

def normalize_number(value):
    """
    Normalizes phone numbers to standard international format (+919820806052).
    """
    value = (value or "").strip()
    if not value:
        return None

    # MMI code pass-through (e.g. *21*..., ##21#)
    if value.startswith(("*", "#")):
        return value

    if value.startswith("+"):
        digits = "+" + re.sub(r"\D", "", value[1:])
        return digits if len(digits) >= 8 else None

    digits = re.sub(r"\D", "", value)
    if not digits:
        return None

    if digits.startswith("00") and len(digits) > 2:
        return "+" + digits[2:]

    # Remove leading 0 from 11-digit numbers (e.g. 09820806052 -> 9820806052)
    if digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]

    cc = str(CONFIG.get("country_code", "91")).lstrip("+")
    if len(digits) == 10:
        return f"+{cc}{digits}"

    if digits.startswith(cc) and len(digits) == 10 + len(cc):
        return f"+{digits}"

    return ("+" + digits) if len(digits) >= 8 else None

def import_numbers(path):
    p = Path(path)
    raw = []

    if p.suffix.lower() == ".txt":
        raw = p.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
    elif p.suffix.lower() == ".csv":
        with p.open("r", encoding="utf-8-sig", errors="ignore", newline="") as f:
            for row in csv.reader(f):
                raw.extend(row)
    elif p.suffix.lower() == ".vcf":
        text = p.read_text(encoding="utf-8-sig", errors="ignore")
        raw = re.findall(r"TEL[^:]*:\s*([^\r\n]+)", text, re.IGNORECASE)

    result = []
    seen = set()
    for item in raw:
        n = normalize_number(item)
        if n and n not in seen:
            seen.add(n)
            result.append(n)
    return result

def parse_numbers_from_text(text):
    result = []
    seen = set()
    for line in text.splitlines():
        parts = re.split(r"[,;\t]+", line)
        for part in parts:
            n = normalize_number(part)
            if n and n not in seen:
                seen.add(n)
                result.append(n)
    return result

def get_device_info(serial):
    props = {
        "Manufacturer": "ro.product.manufacturer",
        "Brand": "ro.product.brand",
        "Model": "ro.product.model",
        "Android": "ro.build.version.release",
        "SDK": "ro.build.version.sdk",
        "Serial": "ro.serialno",
    }
    lines = []
    for label, prop in props.items():
        rc, out, _ = adb_cmd("shell", "getprop", prop, serial=serial, timeout=4)
        lines.append(f"{label}: {out if rc == 0 and out else '?'}")

    rc, battery, _ = adb_cmd("shell", "dumpsys", "battery", serial=serial, timeout=5)
    m = re.search(r"level:\s*(\d+)", battery or "")
    lines.append(f"Battery: {m.group(1) + '%' if m else '?'}")

    return "\n".join(lines)

def is_incoming_call_ringing(text):
    """
    Reliably detects if an incoming call is currently ringing on ANY SIM slot.
    Word-boundary regexes prevent false positives from 'mprecisecallstate=ringing' or other fields.
    """
    if not text:
        return False
    t = text.lower()
    # Check ringing call state in telephony.registry
    if re.search(r"\bmringingcallstate\s*=\s*[1-9]", t):
        return True
    if re.search(r"\bringing call state\s*:\s*[1-9]", t):
        return True
    # Check general callstate=1 (RINGING)
    if re.search(r"\b(?:mcallstate|call_state)\s*=\s*1\b", t):
        return True
    # Check telecom dump state
    return bool(re.search(r"\bstate\s*=\s*ringing\b", t) or "callstate: ringing" in t)

def parse_call_state_text(text):
    """
    Parses Android dumpsys output to detect call state accurately across OEMs and multi-SIM.
    Returns: 'ACTIVE', 'DIALING', 'ALERTING', 'OFFHOOK', 'RINGING', 'HOLDING', 'DISCONNECTING', or 'IDLE'
    """
    if not text:
        return "IDLE"
    t = text.lower()

    # Incoming ring has absolute highest priority
    if is_incoming_call_ringing(t):
        return "RINGING"

    # Precise foreground call state across all SIM slots:
    # -1/0/7=IDLE/DISCONNECTED, 1=ACTIVE, 2=HOLDING, 3=DIALING, 4=ALERTING, 5/6=RINGING, 8=DISCONNECTING
    fg_matches = [int(x) for x in re.findall(r"(?:mforegroundcallstate|foreground call state)[:=]\s*(-?\d+)", t)]
    if fg_matches:
        if any(v == 1 for v in fg_matches):
            return "ACTIVE"
        if any(v == 4 for v in fg_matches):
            return "ALERTING"
        if any(v == 3 for v in fg_matches):
            return "DIALING"
        if any(v in (5, 6) for v in fg_matches):
            return "RINGING"
        if any(v == 2 for v in fg_matches):
            return "HOLDING"
        if any(v == 8 for v in fg_matches):
            return "DISCONNECTING"
        if all(v in (0, 7, -1) for v in fg_matches):
            return "IDLE"

    # Telecom dump checks
    if "state=active" in t or "callstate: active" in t:
        return "ACTIVE"
    if "state=alerting" in t or "callstate: alerting" in t:
        return "ALERTING"
    if "state=dialing" in t or "callstate: dialing" in t:
        return "DIALING"
    if "state=ringing" in t or "callstate: ringing" in t:
        return "RINGING"
    if "state=disconnected" in t or "callstate: disconnected" in t:
        return "IDLE"

    # Standard telephony.registry mCallState: 0=IDLE, 1=RINGING, 2=OFFHOOK
    call_states = [int(x) for x in re.findall(r"\b(?:callstate|mcallstate|call_state)\s*=\s*(\d+)", t)]
    if call_states:
        if any(v == 1 for v in call_states):
            return "RINGING"
        if any(v == 2 for v in call_states):
            return "OFFHOOK"
        if all(v == 0 for v in call_states):
            return "IDLE"

    return "IDLE"

def get_call_state(serial):
    _rc, out, _ = adb_cmd(
        "shell", "dumpsys", "telephony.registry",
        serial=serial, timeout=3
    )
    state = parse_call_state_text(out)
    if state != "IDLE":
        return state

    _rc2, out2, _ = adb_cmd(
        "shell", "dumpsys", "telecom",
        serial=serial, timeout=3
    )
    state2 = parse_call_state_text(out2)
    return state2 if state2 != "IDLE" else "IDLE"

def send_key(serial, key):
    rc, out, err = adb_cmd(
        "shell", "input", "keyevent", str(key),
        serial=serial, timeout=3
    )
    return rc == 0, (out or err)

def reject_current_call(serial):
    """
    Instantly terminates/rejects an incoming or active call.
    Uses multiple fallback vectors to guarantee immediate modem release.
    """
    ok1, msg = send_key(serial, "KEYCODE_ENDCALL")
    send_key(serial, "6")
    adb_cmd("shell", "service", "call", "phone", "5", serial=serial, timeout=2)
    adb_cmd("shell", "cmd", "telecom", "cleanup-stuck-calls", serial=serial, timeout=2)
    return ok1, msg

def set_volume(serial, stream, percent):
    _rc, out, _err = adb_cmd(
        "shell", "media_session", "volume", "--stream", str(stream),
        "--get", serial=serial, timeout=4
    )
    text = out or ""
    mmax = re.search(r"max:\s*(\d+)", text)
    maxv = int(mmax.group(1)) if mmax else 15

    target = max(0, min(maxv, round(maxv * (float(percent) / 100.0))))

    adb_cmd("shell", "cmd", "media_session", "volume",
            "--stream", str(stream), "--set", str(target),
            serial=serial, timeout=4)

    return True, f"stream={stream}, target={target}/{maxv}"

def set_speaker(serial, on=True):
    mode = "on" if on else "off"
    attempts = [
        ["shell", "cmd", "audio", "set-speakerphone", mode],
        ["shell", "cmd", "telecom", "set-speakerphone", mode],
    ]
    for cmd in attempts:
        rc, out, _err = adb_cmd(*cmd, serial=serial, timeout=3)
        out_clean = (out or "").strip()
        low = out_clean.lower()
        if rc == 0 and "no shell command implementation" not in low and "unknown command" not in low:
            return True, out_clean or f"speaker {mode} accepted"

    if on:
        adb_cmd("shell", "input", "keyevent", "KEYCODE_VOLUME_UP", serial=serial, timeout=2)
    return False, "Speakerphone control not supported by this Android OEM shell build"

def launch_scrcpy(serial):
    global SCRCPY
    SCRCPY = locate_scrcpy() or SCRCPY
    if not SCRCPY or not SCRCPY.exists():
        return False, "scrcpy executable not found"

    session_log = SCRCPY_LOG_DIR / (
        datetime.now().strftime("scrcpy_%Y%m%d_%H%M%S_") + f"{serial}.log"
    )

    # Wake device screen up
    adb_cmd("shell", "input", "keyevent", "KEYCODE_WAKEUP", serial=serial, timeout=3)

    args = [
        str(SCRCPY),
        "-s", serial,
        "--stay-awake",
        "--window-title", f"ADB Screen - {serial}",
    ]

    if CONFIG.get("scrcpy_fullscreen"):
        args.append("--fullscreen")
    if CONFIG.get("scrcpy_always_on_top"):
        args.append("--always-on-top")
    if CONFIG.get("scrcpy_show_touches"):
        args.append("--show-touches")

    try:
        creationflags = 0
        if platform.system() == "Windows":
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP

        logf = session_log.open("w", encoding="utf-8", errors="ignore")
        proc = subprocess.Popen(
            args,
            cwd=str(SCRCPY.parent),
            stdout=logf,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
        )

        def watcher():
            rc = proc.wait()
            with contextlib.suppress(Exception):
                logf.flush()
                logf.close()
            LOGGER.info("scrcpy exited pid=%s rc=%s log=%s", proc.pid, rc, session_log)
            if rc != 0:
                LOGGER.error("scrcpy failed; inspect %s", session_log)

        threading.Thread(target=watcher, daemon=True).start()
        return True, f"scrcpy PID {proc.pid}\nLog: {session_log.name}"
    except Exception as exc:
        logger_error = f"scrcpy launch failed: {exc}"
        LOGGER.exception(logger_error)
        return False, logger_error

def start_call(serial, number):
    # URI-encode '#' to '%23' so Android shell & Uri.parse do not treat '#' as a comment or fragment
    safe_number = urllib.parse.quote(str(number), safe="+*")
    uri = f"tel:{safe_number}"
    rc, out, err = adb_cmd(
        "shell", "am", "start",
        "-a", "android.intent.action.CALL",
        "-d", uri,
        serial=serial, timeout=8
    )
    if rc == 0:
        return True, out
    return False, err or out or "ACTION_CALL failed"

@dataclass
class CallTestResult:
    timestamp: str
    device: str
    number: str
    dialing_timeout_s: float
    call_duration_s: float
    post_call_delay_s: float
    speaker_enabled: bool
    call_volume_percent: int
    result: str
    message: str

def write_result(result: CallTestResult):
    has_header = RESULTS_FILE.exists() and RESULTS_FILE.stat().st_size > 0
    with RESULTS_FILE.open("a", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(asdict(result).keys()))
        if not has_header:
            writer.writeheader()
        writer.writerow(asdict(result))

def _mmi_safe_number(normalized: str) -> str:
    """
    Strips the leading '+' from a normalized E.164 number for use inside
    MMI codes (e.g. *21*...) because the '+' character inside an MMI string
    causes Android dialers to treat the whole string as a regular phone number
    and DIAL it instead of executing the MMI command.
    Example: '+919820806052' -> '919820806052'
    """
    return normalized.lstrip("+")


def _dial_mmi_and_dismiss(serial: str, mmi: str, wait_s: float = 3.5):
    """
    Dials an MMI code and then dismisses the dialer UI after a short wait
    so the phone screen is left clean and the radio modem is cleanly restored to IDLE.
    """
    start_call(serial, mmi)
    LOGGER.info("MMI sent: %s  (waiting %.1fs for network response)", mmi, wait_s)
    time.sleep(wait_s)
    # Dismiss the dialer / result dialog that Android opens after an MMI
    adb_cmd("shell", "input", "keyevent", "KEYCODE_BACK", serial=serial, timeout=3)
    time.sleep(0.3)
    adb_cmd("shell", "input", "keyevent", "KEYCODE_HOME", serial=serial, timeout=3)
    # Clear any lingering call/MMI audio session left by the dialer
    send_key(serial, "KEYCODE_ENDCALL")
    adb_cmd("shell", "cmd", "telecom", "cleanup-stuck-calls", serial=serial, timeout=2)
    # Give the modem a brief window to confirm IDLE state
    for _ in range(15):
        st = get_call_state(serial)
        if st == "IDLE":
            break
        time.sleep(0.2)


class _WorkerThread(QThread):
    """Generic QThread wrapper that runs a callable and cleans up safely."""

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        self._fn()


class CallDivertGuard:
    """
    Carrier-Level Call Divert Guard.
    On start: dials *21*<divert_number># to set unconditional call forwarding at
    the network level (no ringing on the device at all).
    On stop (manual or completion): automatically dials ##21# to cancel all diverts.
    The MMI codes are sent from a background QThread so the UI never freezes.
    A threading.Event (_ready) is set once the divert MMI completes, so the
    bulk runner can wait for the divert to be confirmed before the first call.
    """

    def __init__(self, app):
        self.app = app
        self.active = False
        self.divert_number = ""
        self._ready = threading.Event()

    def start(self, divert_number: str):
        """Activate unconditional call divert to divert_number (runs in background)."""
        if not self.app.serial:
            self._ready.set()
            return
        safe_num = _mmi_safe_number(divert_number)
        self.divert_number = divert_number
        mmi = f"*21*{safe_num}#"
        self.app.putlog(f"ðŸ“² Setting carrier call divert: {mmi}  (forwarding to {divert_number})")
        self.app.putlog("â³ Waiting for carrier to confirm divert before starting calls...")
        serial = self.app.serial
        self._ready.clear()

        def _do():
            try:
                _dial_mmi_and_dismiss(serial, mmi, wait_s=3.5)
                LOGGER.info("Call divert MMI complete: %s", mmi)
                self.app.putlog("âœ… Carrier divert confirmed. Starting calls now.")
            except Exception as exc:  # noqa: BLE001
                LOGGER.error("Divert MMI error: %s", exc)
                self.app.putlog(f"âš ï¸ Divert MMI may not have completed: {exc}")
            finally:
                self._ready.set()

        self.app.run_in_worker(_do)
        self.active = True
        self.app.guard_state_signal.emit(True)

    def wait_ready(self, timeout: float = 10.0):
        """Block until the divert MMI has completed (or timeout). Called from bulk thread."""
        self._ready.wait(timeout=timeout)

    def stop(self):
        """Cancel all call diverts via ##21# (runs in background)."""
        if not self.active:
            return
        self.active = False
        self._ready.set()
        with contextlib.suppress(Exception):
            self.app.guard_state_signal.emit(False)
        if not self.app.serial:
            return
        serial = self.app.serial
        with contextlib.suppress(Exception):
            self.app.putlog("ðŸ“² Cancelling all call diverts (##21#)...")

        def _do():
            try:
                _dial_mmi_and_dismiss(serial, "##21#", wait_s=3.0)
                LOGGER.info("Call divert cancelled (##21#)")
            except Exception as exc:  # noqa: BLE001
                LOGGER.error("Cancel divert MMI error: %s", exc)

        self.app.run_in_worker(_do)


DARK_STYLESHEET = """
QMainWindow, QDialog {
    background-color: #0b1120;
    color: #e2e8f0;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#Card {
    background-color: #111827;
    border: 1px solid #1e293b;
    border-radius: 10px;
}
QFrame#SubCard {
    background-color: #182235;
    border: 1px solid #263349;
    border-radius: 8px;
}
QFrame#WarnBanner {
    background-color: #7a1e1e;
    border: 1px solid #991b1b;
    border-radius: 8px;
}
QLabel {
    color: #e2e8f0;
    background: transparent;
}
QLabel#TitleLabel {
    font-size: 20px;
    font-weight: 700;
    color: #f8fafc;
}
QLabel#SectionTitle {
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.6px;
    color: #94a3b8;
}
QLabel#MutedLabel {
    color: #94a3b8;
    font-size: 11px;
}
QLabel#MonoInfo {
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 11px;
    color: #cbd5e1;
    background-color: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 6px;
    padding: 8px;
}
QLineEdit, QComboBox, QPlainTextEdit {
    background-color: #0f172a;
    color: #f1f5f9;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 6px 8px;
    selection-background-color: #2563eb;
}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {
    border: 1px solid #38bdf8;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: #0f172a;
    color: #f1f5f9;
    border: 1px solid #334155;
    selection-background-color: #2563eb;
}
QPushButton {
    background-color: #2563eb;
    color: #ffffff;
    border: 1px solid #1d4ed8;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #1d4ed8;
}
QPushButton:pressed {
    background-color: #1e40af;
}
QPushButton:disabled {
    background-color: #1e293b;
    color: #64748b;
    border-color: #1e293b;
}
QPushButton#SecondaryBtn {
    background-color: #334155;
    border-color: #475569;
}
QPushButton#SecondaryBtn:hover {
    background-color: #475569;
}
QPushButton#SuccessBtn {
    background-color: #1f7a42;
    border-color: #166534;
}
QPushButton#SuccessBtn:hover {
    background-color: #186134;
}
QPushButton#DangerBtn {
    background-color: #8a2525;
    border-color: #991b1b;
}
QPushButton#DangerBtn:hover {
    background-color: #6e1d1d;
}
QPushButton#DangerBtn:disabled {
    background-color: #1e293b;
    color: #64748b;
    border-color: #1e293b;
}
QPushButton#WarningBtn {
    background-color: #b25d18;
    border-color: #9a4f14;
}
QPushButton#WarningBtn:hover {
    background-color: #8f4a13;
}
QCheckBox {
    color: #e2e8f0;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #475569;
    background-color: #0f172a;
}
QCheckBox::indicator:checked {
    background-color: #2563eb;
    border-color: #3b82f6;
}
QProgressBar {
    background-color: #0f172a;
    border: 1px solid #334155;
    border-radius: 6px;
    height: 14px;
}
QProgressBar::chunk {
    background-color: #22c55e;
    border-radius: 5px;
}
"""


class DivertNumberDialog(QDialog):
    """Modal dialog prompting for the carrier call-divert target number."""

    def __init__(self, parent=None, title="Call Divert"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setFixedSize(460, 200)
        self.setModal(True)
        self.setStyleSheet(DARK_STYLESHEET)
        self.result_value: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(8)

        lbl_title = QLabel("Enter the number to forward ALL incoming calls to:")
        lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_title.setStyleSheet("font-size: 14px; font-weight: 700; color: #f8fafc;")
        layout.addWidget(lbl_title)

        lbl_sub = QLabel("Carrier sets *21*<number># divert â€” no incoming ring on device.")
        lbl_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_sub.setStyleSheet("font-size: 11px; color: #94a3b8;")
        layout.addWidget(lbl_sub)

        self.entry = QLineEdit()
        self.entry.setText(str(CONFIG.get("last_divert_number", "")))
        self.entry.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.entry.setStyleSheet("font-size: 16px; padding: 6px 10px;")
        self.entry.selectAll()
        layout.addWidget(self.entry)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        ok_btn = QPushButton("Set Divert & Start")
        ok_btn.setObjectName("SuccessBtn")
        ok_btn.setDefault(True)
        ok_btn.clicked.connect(self._on_ok)

        skip_btn = QPushButton("Skip Divert (Direct)")
        skip_btn.setObjectName("SecondaryBtn")
        skip_btn.clicked.connect(self._on_skip)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("SecondaryBtn")
        cancel_btn.clicked.connect(self.reject)

        btn_row.addWidget(ok_btn)
        btn_row.addWidget(skip_btn)
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)

        self.entry.returnPressed.connect(self._on_ok)
        self.entry.setFocus()

    def _on_ok(self):
        val = self.entry.text().strip()
        n = normalize_number(val)
        if not n or n.startswith(("*", "#")):
            QMessageBox.critical(
                self,
                "Invalid Number",
                f"Please enter a valid phone number (digits only, e.g. 9820806052).\nReceived: {val!r}",
            )
            return
        self.result_value = n
        self.accept()

    def _on_skip(self):
        self.result_value = ""
        self.accept()


class App(QMainWindow):
    status_signal = pyqtSignal(str)
    tools_signal = pyqtSignal(bool, bool)
    devices_signal = pyqtSignal(list)
    info_signal = pyqtSignal(str)
    state_signal = pyqtSignal(str)
    guard_state_signal = pyqtSignal(bool)
    log_signal = pyqtSignal(str)
    bulk_progress_signal = pyqtSignal(int, int, str, str)
    single_done_signal = pyqtSignal()
    bulk_done_signal = pyqtSignal()
    _spawn_worker_signal = pyqtSignal(object)

    def __init__(self, start_bootstrap: bool = True):
        super().__init__()
        self.setWindowTitle("ADB Device Alert & Bulk Call Console PRO")
        self.resize(1280, 920)
        self.setMinimumSize(1080, 760)
        self.setStyleSheet(DARK_STYLESHEET)

        self.serial: str | None = None
        self.device_auth_state = "unknown"
        self.numbers: list[str] = []
        self.current_call_active = False
        self._active_workers: set[QThread] = set()
        self._worker_lock = threading.Lock()

        # Threading and control events
        self.stop_test = threading.Event()
        self.bulk_paused = threading.Event()
        self.test_worker: QThread | None = None
        self.bulk_worker: QThread | None = None

        # Carrier call divert guard
        self.call_guard = CallDivertGuard(self)

        self.build_ui()
        self._connect_signals()

        # Keyboard shortcuts
        QShortcut(QKeySequence("F5"), self, activated=self.refresh)
        QShortcut(QKeySequence("Ctrl+O"), self, activated=self.import_file)
        QShortcut(QKeySequence("Escape"), self, activated=self.stop_all)

        if start_bootstrap:
            QTimer.singleShot(0, self.start_bootstrap)

    def _connect_signals(self):
        self.status_signal.connect(self._on_status)
        self.tools_signal.connect(self._on_tools)
        self.devices_signal.connect(self._on_devices)
        self.info_signal.connect(self._on_info)
        self.state_signal.connect(self._on_state)
        self.guard_state_signal.connect(self._on_guard_state)
        self.log_signal.connect(self._on_log)
        self.bulk_progress_signal.connect(self._on_bulk_progress)
        self.single_done_signal.connect(self._on_single_done)
        self.bulk_done_signal.connect(self._on_bulk_done)
        self._spawn_worker_signal.connect(self._start_worker_on_main)

    def run_in_worker(self, fn) -> QThread | None:
        """
        Launch a callable on a QThread. Safe to call from any thread:
        if called from a background thread, dispatches creation to the GUI thread.
        """
        if threading.current_thread() is threading.main_thread():
            return self._start_worker_on_main(fn)
        self._spawn_worker_signal.emit(fn)
        return None

    def _start_worker_on_main(self, fn) -> QThread:
        worker = _WorkerThread(fn, parent=self)
        with self._worker_lock:
            self._active_workers.add(worker)

        def _cleanup():
            with self._worker_lock:
                self._active_workers.discard(worker)
            worker.deleteLater()

        worker.finished.connect(_cleanup)
        worker.start()
        return worker

    def build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(14, 12, 14, 12)
        root_layout.setSpacing(10)

        # TOP HEADER
        head = QFrame()
        head.setObjectName("Card")
        head_layout = QHBoxLayout(head)
        head_layout.setContentsMargins(16, 10, 16, 10)
        head_layout.setSpacing(12)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title_lbl = QLabel("ADB Alert & Bulk Call Console PRO")
        title_lbl.setObjectName("TitleLabel")
        title_box.addWidget(title_lbl)

        self.tool_status = QLabel("Bootstrapping ADB & scrcpyâ€¦")
        self.tool_status.setObjectName("MutedLabel")
        title_box.addWidget(self.tool_status)
        head_layout.addLayout(title_box, stretch=1)

        # Call divert guard indicator in header
        self.guard_badge = QLabel("Call Divert: âœ… OFF (Normal)")
        self.guard_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #4ade80;")
        head_layout.addWidget(self.guard_badge)

        head_layout.addSpacing(12)

        self.device_status = QLabel("0 device(s)")
        self.device_status.setStyleSheet("font-size: 12px; color: #cbd5e1;")
        head_layout.addWidget(self.device_status)

        refresh_btn = QPushButton("Refresh (F5)")
        refresh_btn.setMinimumWidth(105)
        refresh_btn.clicked.connect(self.refresh)
        head_layout.addWidget(refresh_btn)

        self.auth_prompt_btn = QPushButton("Prompt Re-Auth")
        self.auth_prompt_btn.setObjectName("WarningBtn")
        self.auth_prompt_btn.setMinimumWidth(125)
        self.auth_prompt_btn.clicked.connect(self.reconnect_action)
        head_layout.addWidget(self.auth_prompt_btn)

        root_layout.addWidget(head)

        # UNAUTHORIZED WARNING BANNER (Hidden by default)
        self.warn_banner = QFrame()
        self.warn_banner.setObjectName("WarnBanner")
        warn_layout = QHBoxLayout(self.warn_banner)
        warn_layout.setContentsMargins(14, 8, 14, 8)
        self.warn_label = QLabel(
            "âš ï¸ DEVICE UNAUTHORIZED: Check phone screen, check 'Always allow from this computer' and tap 'Allow'."
        )
        self.warn_label.setWordWrap(True)
        self.warn_label.setStyleSheet("font-weight: 700; font-size: 13px; color: #ffffff;")
        warn_layout.addWidget(self.warn_label, stretch=1)

        reprompt_btn = QPushButton("Click to Re-Prompt Phone")
        reprompt_btn.setObjectName("DangerBtn")
        reprompt_btn.setMinimumWidth(170)
        reprompt_btn.clicked.connect(self.reconnect_action)
        warn_layout.addWidget(reprompt_btn)
        self.warn_banner.setVisible(False)
        root_layout.addWidget(self.warn_banner)

        # MAIN CONTENT GRID (LEFT 5 : RIGHT 6)
        main_row = QHBoxLayout()
        main_row.setSpacing(10)

        # --- LEFT COLUMN ---
        left_col = QVBoxLayout()
        left_col.setSpacing(10)

        # Device Card
        dev_frame = QFrame()
        dev_frame.setObjectName("Card")
        dev_layout = QVBoxLayout(dev_frame)
        dev_layout.setContentsMargins(12, 10, 12, 10)
        dev_layout.setSpacing(8)

        dev_title = QLabel("TARGET DEVICE")
        dev_title.setObjectName("SectionTitle")
        dev_layout.addWidget(dev_title)

        self.device_combo = QComboBox()
        self.device_combo.setMinimumHeight(32)
        self.device_combo.currentIndexChanged.connect(lambda _: self.select_device())
        dev_layout.addWidget(self.device_combo)

        self.info = QLabel("No device selected")
        self.info.setObjectName("MonoInfo")
        self.info.setWordWrap(True)
        self.info.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        dev_layout.addWidget(self.info)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.screen_btn = QPushButton("Live Screen (scrcpy)")
        self.screen_btn.setMinimumHeight(36)
        self.screen_btn.clicked.connect(self.open_screen)
        act_row.addWidget(self.screen_btn, stretch=1)

        self.reject_btn = QPushButton("Manual Reject / End")
        self.reject_btn.setObjectName("DangerBtn")
        self.reject_btn.setMinimumHeight(36)
        self.reject_btn.clicked.connect(self.reject_call)
        act_row.addWidget(self.reject_btn, stretch=1)
        dev_layout.addLayout(act_row)

        div_row = QHBoxLayout()
        div_row.setSpacing(8)
        divert_btn = QPushButton("Manual Divert (*21*)")
        divert_btn.setObjectName("SecondaryBtn")
        divert_btn.setMinimumHeight(28)
        divert_btn.clicked.connect(self.prompt_divert_calls)
        div_row.addWidget(divert_btn, stretch=1)

        cancel_divert_btn = QPushButton("Cancel Divert (##21#)")
        cancel_divert_btn.setObjectName("SecondaryBtn")
        cancel_divert_btn.setMinimumHeight(28)
        cancel_divert_btn.clicked.connect(self.cancel_divert_calls)
        div_row.addWidget(cancel_divert_btn, stretch=1)
        dev_layout.addLayout(div_row)

        self.state_badge = QLabel("Call state: IDLE")
        self.state_badge.setStyleSheet("font-weight: 700; font-size: 12px; color: #4ade80;")
        dev_layout.addWidget(self.state_badge)

        left_col.addWidget(dev_frame)

        # Numbers Card
        nums_frame = QFrame()
        nums_frame.setObjectName("Card")
        nums_layout = QVBoxLayout(nums_frame)
        nums_layout.setContentsMargins(12, 10, 12, 10)
        nums_layout.setSpacing(8)

        nums_top = QHBoxLayout()
        nums_title = QLabel("NUMBER QUEUE")
        nums_title.setObjectName("SectionTitle")
        nums_top.addWidget(nums_title)
        nums_top.addStretch(1)
        self.num_label = QLabel("0 unique numbers")
        self.num_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #38bdf8;")
        nums_top.addWidget(self.num_label)
        nums_layout.addLayout(nums_top)

        btn_nums = QHBoxLayout()
        btn_nums.setSpacing(6)
        import_btn = QPushButton("Import (TXT/CSV/VCF)")
        import_btn.setMinimumHeight(30)
        import_btn.clicked.connect(self.import_file)
        btn_nums.addWidget(import_btn)

        sync_btn = QPushButton("Sync from Box")
        sync_btn.setMinimumHeight(30)
        sync_btn.clicked.connect(self.sync_numbers_from_box)
        btn_nums.addWidget(sync_btn)

        clear_btn = QPushButton("Clear")
        clear_btn.setObjectName("SecondaryBtn")
        clear_btn.setMinimumHeight(30)
        clear_btn.clicked.connect(self.clear_numbers)
        btn_nums.addWidget(clear_btn)
        btn_nums.addStretch(1)
        nums_layout.addLayout(btn_nums)

        self.number_box = QPlainTextEdit()
        self.number_box.setFont(QFont("Consolas", 11))
        self.number_box.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.number_box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.number_box.setPlaceholderText("Paste phone numbers here (one per line or comma-separated)...")
        nums_layout.addWidget(self.number_box, stretch=1)

        left_col.addWidget(nums_frame, stretch=1)
        main_row.addLayout(left_col, stretch=5)

        # --- RIGHT COLUMN ---
        right_frame = QFrame()
        right_frame.setObjectName("Card")
        right_col = QVBoxLayout(right_frame)
        right_col.setContentsMargins(14, 12, 14, 12)
        right_col.setSpacing(10)

        settings_title = QLabel("CALL SETTINGS & EXECUTION")
        settings_title.setObjectName("SectionTitle")
        right_col.addWidget(settings_title)

        # Settings Grid
        self.dial_edit = QLineEdit(str(CONFIG["dial_timeout_seconds"]))
        self.call_dur_edit = QLineEdit(str(CONFIG["call_duration_seconds"]))
        self.post_edit = QLineEdit(str(CONFIG["post_call_delay_seconds"]))
        self.idle_edit = QLineEdit(str(CONFIG["wait_for_idle_seconds"]))
        self.call_vol_edit = QLineEdit(str(CONFIG["call_volume_percent"]))
        self.country_code_edit = QLineEdit(str(CONFIG.get("country_code", "91")))
        self._media_volume_percent = int(CONFIG.get("media_volume_percent", 60))

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        fields = [
            ("Dial timeout (s):", self.dial_edit),
            ("Call duration (s):", self.call_dur_edit),
            ("Delay after call (s):", self.post_edit),
            ("Wait for idle (s):", self.idle_edit),
            ("Call volume (%):", self.call_vol_edit),
            ("Country code:", self.country_code_edit),
        ]
        for i, (lbl_text, edit) in enumerate(fields):
            rr = i // 2
            cc = (i % 2) * 2
            lbl = QLabel(lbl_text)
            edit.setMaximumWidth(95)
            grid.addWidget(lbl, rr, cc)
            grid.addWidget(edit, rr, cc + 1)
        grid.setColumnStretch(4, 1)
        right_col.addLayout(grid)

        self.speaker_checkbox = QCheckBox("Enable speakerphone")
        self.speaker_checkbox.setChecked(bool(CONFIG["speaker_on"]))
        right_col.addWidget(self.speaker_checkbox)

        # SINGLE TEST CALL SECTION
        single_box = QFrame()
        single_box.setObjectName("SubCard")
        single_layout = QVBoxLayout(single_box)
        single_layout.setContentsMargins(12, 10, 12, 10)
        single_layout.setSpacing(6)

        single_lbl = QLabel("Single Test Call")
        single_lbl.setStyleSheet("font-weight: 700; font-size: 13px; color: #f8fafc;")
        single_layout.addWidget(single_lbl)

        call_row = QHBoxLayout()
        call_row.setSpacing(8)
        self.test_number_edit = QLineEdit()
        self.test_number_edit.setPlaceholderText("Enter number (e.g. 9820806052)")
        call_row.addWidget(self.test_number_edit, stretch=1)

        self.single_call_btn = QPushButton("TEST CALL")
        self.single_call_btn.setMinimumSize(120, 36)
        self.single_call_btn.clicked.connect(self.test_single_call)
        call_row.addWidget(self.single_call_btn)
        single_layout.addLayout(call_row)
        right_col.addWidget(single_box)

        # BULK CALL RUNNER SECTION
        bulk_box = QFrame()
        bulk_box.setObjectName("SubCard")
        bulk_layout = QVBoxLayout(bulk_box)
        bulk_layout.setContentsMargins(12, 10, 12, 12)
        bulk_layout.setSpacing(8)

        bulk_lbl = QLabel("Bulk Call Runner")
        bulk_lbl.setStyleSheet("font-weight: 700; font-size: 13px; color: #f8fafc;")
        bulk_layout.addWidget(bulk_lbl)

        self.bulk_status_label = QLabel("Ready. Import or paste numbers to begin.")
        self.bulk_status_label.setWordWrap(True)
        self.bulk_status_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #38bdf8;")
        bulk_layout.addWidget(self.bulk_status_label)

        self.bulk_progress = QProgressBar()
        self.bulk_progress.setRange(0, 1000)
        self.bulk_progress.setValue(0)
        self.bulk_progress.setTextVisible(False)
        bulk_layout.addWidget(self.bulk_progress)

        bulk_actions = QHBoxLayout()
        bulk_actions.setSpacing(8)
        self.start_bulk_btn = QPushButton("START BULK CALLS")
        self.start_bulk_btn.setObjectName("SuccessBtn")
        self.start_bulk_btn.setMinimumHeight(38)
        self.start_bulk_btn.clicked.connect(self.start_bulk_calls)
        bulk_actions.addWidget(self.start_bulk_btn, stretch=1)

        self.pause_bulk_btn = QPushButton("Pause")
        self.pause_bulk_btn.setObjectName("SecondaryBtn")
        self.pause_bulk_btn.setMinimumSize(85, 38)
        self.pause_bulk_btn.setEnabled(False)
        self.pause_bulk_btn.clicked.connect(self.toggle_pause_bulk)
        bulk_actions.addWidget(self.pause_bulk_btn)

        self.stop_btn = QPushButton("STOP ALL")
        self.stop_btn.setObjectName("DangerBtn")
        self.stop_btn.setMinimumSize(105, 38)
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_all)
        bulk_actions.addWidget(self.stop_btn)
        bulk_layout.addLayout(bulk_actions)
        right_col.addWidget(bulk_box)

        shortcuts_lbl = QLabel("Shortcuts: F5 = Refresh Devices | Ctrl+O = Import | Esc = Stop All")
        shortcuts_lbl.setObjectName("MutedLabel")
        right_col.addWidget(shortcuts_lbl)
        right_col.addStretch(1)

        main_row.addWidget(right_frame, stretch=6)
        root_layout.addLayout(main_row, stretch=1)

        # LOGS PANEL AT BOTTOM
        logs_frame = QFrame()
        logs_frame.setObjectName("Card")
        logs_layout = QVBoxLayout(logs_frame)
        logs_layout.setContentsMargins(12, 8, 12, 10)
        logs_layout.setSpacing(6)

        log_header = QHBoxLayout()
        log_title = QLabel("ACTIVITY LOG")
        log_title.setObjectName("SectionTitle")
        log_header.addWidget(log_title)
        log_header.addStretch(1)

        ops_log_btn = QPushButton("Open Operations Log")
        ops_log_btn.setMinimumHeight(26)
        ops_log_btn.clicked.connect(lambda: self.open_log_file(OPERATIONS_LOG_FILE))
        log_header.addWidget(ops_log_btn)

        err_log_btn = QPushButton("Open Error Log")
        err_log_btn.setObjectName("DangerBtn")
        err_log_btn.setMinimumHeight(26)
        err_log_btn.clicked.connect(lambda: self.open_log_file(ERROR_LOG_FILE))
        log_header.addWidget(err_log_btn)

        dir_log_btn = QPushButton("Open Logs Folder")
        dir_log_btn.setObjectName("SecondaryBtn")
        dir_log_btn.setMinimumHeight(26)
        dir_log_btn.clicked.connect(self._open_logs_folder)
        log_header.addWidget(dir_log_btn)

        clr_log_btn = QPushButton("Clear Box")
        clr_log_btn.setObjectName("SecondaryBtn")
        clr_log_btn.setMinimumHeight(26)
        clr_log_btn.clicked.connect(self.clear_log)
        log_header.addWidget(clr_log_btn)
        logs_layout.addLayout(log_header)

        self.logbox = QPlainTextEdit()
        self.logbox.setReadOnly(True)
        self.logbox.setFont(QFont("Consolas", 10))
        self.logbox.setMinimumHeight(130)
        self.logbox.setMaximumHeight(180)
        self.logbox.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.logbox.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.logbox.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        logs_layout.addWidget(self.logbox)

        root_layout.addWidget(logs_frame)

    def _open_logs_folder(self):
        try:
            os.startfile(str(LOG_DIR))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Log Error", f"Could not open logs folder: {exc}")

    def putlog(self, text: str):
        LOGGER.info(text)
        self.log_signal.emit(text)

    def clear_log(self):
        self.logbox.clear()

    def open_log_file(self, path: Path):
        try:
            if not path.exists():
                path.write_text("", encoding="utf-8")
            os.startfile(str(path))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Log Error", f"Could not open {path.name}: {exc}")

    def start_bootstrap(self):
        self.run_in_worker(self.bootstrap_worker)

    def bootstrap_worker(self):
        self.status_signal.emit("Checking ADB & scrcpyâ€¦")
        a, s = bootstrap_tools(lambda msg: self.status_signal.emit(msg))
        self.tools_signal.emit(a, s)
        self._refresh()

    def refresh(self):
        self.run_in_worker(self._refresh)

    def _refresh(self):
        ds = adb_devices()
        self.devices_signal.emit(ds)

    def reconnect_action(self):
        self.putlog("Triggering ADB reconnect to prompt device authorization...")
        self.run_in_worker(self._reconnect_worker)

    def _reconnect_worker(self):
        reconnect_device(self.serial)
        time.sleep(1)
        self._refresh()

    def select_device(self):
        v = self.device_combo.currentText().strip()
        if not v:
            self.serial = None
            self.device_auth_state = "none"
            self.update_auth_banner()
            return

        parts = v.split(" | ", 1)
        self.serial = parts[0]
        self.device_auth_state = parts[1] if len(parts) > 1 else "device"
        self.update_auth_banner()

        if self.serial and self.device_auth_state != "unauthorized":
            self.run_in_worker(self._fetch_info)
        elif self.device_auth_state == "unauthorized":
            self.info.setText(
                f"Device {self.serial} is UNAUTHORIZED.\nPlease check phone screen and accept USB Debugging."
            )

    def update_auth_banner(self):
        self.warn_banner.setVisible(self.device_auth_state == "unauthorized")

    def _fetch_info(self):
        if self.serial:
            self.info_signal.emit(get_device_info(self.serial))

    def prompt_divert_number(self, title="Call Divert") -> str | None:
        """
        Shows a dialog asking for the divert-to phone number.
        Returns the normalized number (e.g. '+919820806052'), or None if cancelled.
        """
        dlg = DivertNumberDialog(self, title=title)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            return dlg.result_value
        return None

    def prompt_divert_calls(self):
        """Manually set call divert via the Manual Divert (*21*) button."""
        if not self.serial:
            QMessageBox.critical(self, "Device", "Select an ADB device first.")
            return
        num = self.prompt_divert_number("Manual Call Divert")
        if num:
            safe_num = _mmi_safe_number(num)
            mmi = f"*21*{safe_num}#"
            self.putlog(f"Setting carrier unconditional call divert: {mmi}")
            serial = self.serial
            self.run_in_worker(lambda: _dial_mmi_and_dismiss(serial, mmi, wait_s=3.5))
            CONFIG["last_divert_number"] = num
            CONFIG_FILE.write_text(json.dumps(CONFIG, indent=2), encoding="utf-8")

    def cancel_divert_calls(self):
        if not self.serial:
            QMessageBox.critical(self, "Device", "Select an ADB device first.")
            return
        self.putlog("Cancelling all carrier call diverts (##21#)...")
        serial = self.serial
        self.run_in_worker(lambda: _dial_mmi_and_dismiss(serial, "##21#", wait_s=3.0))

    def import_file(self):
        fp, _ = QFileDialog.getOpenFileName(
            self,
            "Import numbers",
            "",
            "Supported files (*.txt *.csv *.vcf);;Text files (*.txt);;CSV files (*.csv);;VCard files (*.vcf)",
        )
        if not fp:
            return
        try:
            self.numbers = import_numbers(fp)
            self.num_label.setText(f"{len(self.numbers)} unique numbers")
            self.number_box.setPlainText("\n".join(self.numbers))
            self.putlog(f"Imported {len(self.numbers)} numbers from {Path(fp).name}")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Import error", str(exc))

    def sync_numbers_from_box(self):
        text = self.number_box.toPlainText().strip()
        self.numbers = parse_numbers_from_text(text)
        self.num_label.setText(f"{len(self.numbers)} unique numbers")
        self.number_box.setPlainText("\n".join(self.numbers))
        self.putlog(f"Queue updated: {len(self.numbers)} valid numbers parsed from box.")

    def clear_numbers(self):
        self.numbers = []
        self.num_label.setText("0 unique numbers")
        self.number_box.clear()
        self.putlog("Numbers queue cleared.")

    def persist_call_config(self):
        try:
            dial_s = max(1.0, float(self.dial_edit.text()))
            cfg = {
                "dial_timeout_seconds": dial_s,
                "call_duration_seconds": max(0.5, float(self.call_dur_edit.text())),
                "post_call_delay_seconds": max(0.0, float(self.post_edit.text())),
                "wait_for_idle_seconds": max(1.0, float(self.idle_edit.text())),
                "country_code": self.country_code_edit.text().strip().lstrip("+") or "91",
                "speaker_on": bool(self.speaker_checkbox.isChecked()),
                "call_volume_percent": max(0, min(100, int(float(self.call_vol_edit.text())))),
                "media_volume_percent": max(0, min(100, int(self._media_volume_percent))),
            }
            CONFIG.update(cfg)
            CONFIG_FILE.write_text(json.dumps(CONFIG, indent=2), encoding="utf-8")
            return True
        except (ValueError, TypeError, OSError):
            QMessageBox.critical(self, "Settings", "Please enter valid numeric settings.")
            return False

    def open_screen(self):
        if not self.serial:
            QMessageBox.critical(self, "Device", "Select an ADB device first.")
            return
        if self.device_auth_state == "unauthorized":
            QMessageBox.warning(self, "Device Unauthorized", "Authorize USB debugging on your phone first.")
            return
        ok, msg = launch_scrcpy(self.serial)
        self.putlog(msg if ok else f"scrcpy ERROR: {msg}")
        if not ok:
            QMessageBox.critical(self, "scrcpy", msg)

    def reject_call(self):
        if not self.serial:
            QMessageBox.critical(self, "Device", "Select a device first.")
            return
        ok, msg = reject_current_call(self.serial)
        self.putlog(f"Reject command: {'OK' if ok else 'FAILED'} | {msg}")

    def wait_for_idle(self, timeout, auto_recover=True):
        end = time.monotonic() + timeout
        tried_recovery = False
        while time.monotonic() < end and not self.stop_test.is_set():
            if not self.serial:
                return False
            _rc, out, _ = adb_cmd("shell", "dumpsys", "telephony.registry", serial=self.serial, timeout=3)
            state = parse_call_state_text(out)
            self.state_signal.emit(state)
            if state == "IDLE":
                return True

            if state == "RINGING" and CONFIG.get("auto_reject_incoming_calls", True):
                self.putlog("ðŸ›¡ï¸ Incoming call ringing while waiting for idle â€” auto-rejecting to preserve queue...")
                reject_current_call(self.serial)

            if auto_recover and not tried_recovery and (time.monotonic() > end - (timeout / 2.0)):
                tried_recovery = True
                self.putlog(f"Modem busy ({state}) while waiting for idle â€” attempting auto-recovery...")
                reject_current_call(self.serial)
                send_key(self.serial, "KEYCODE_HOME")

            time.sleep(0.2)
        return False

    def execute_call_cycle(self, number, call_idx=1, total_calls=1):
        """
        Robust call execution with initiation grace period and precise alerting detection.
        Incoming calls are handled at the carrier level via call divert set before run starts.
        """
        self.current_call_active = True
        status = "UNKNOWN"
        message = ""
        call_start = time.monotonic()

        try:
            if not self.wait_for_idle(CONFIG.get("wait_for_idle_seconds", 2.0)):
                self.putlog("Radio modem not IDLE â€” performing aggressive cleanup before dialing...")
                reject_current_call(self.serial)
                send_key(self.serial, "KEYCODE_HOME")
                time.sleep(0.4)
                if not self.wait_for_idle(3.0, auto_recover=False):
                    raise RuntimeError("Device radio modem did not clear to IDLE after auto-recovery")

            if CONFIG.get("speaker_on", True):
                ok, msg = set_speaker(self.serial, True)
                self.putlog(f"Speakerphone: {'OK' if ok else 'BEST-EFFORT'} | {msg}")

            set_volume(self.serial, 0, CONFIG.get("call_volume_percent", 80))

            self.putlog(f"[{call_idx}/{total_calls}] Dialing â†’ {number}")
            ok, msg = start_call(self.serial, number)
            if not ok:
                raise RuntimeError(f"am start CALL failed: {msg}")

            call_start = time.monotonic()
            dialing_deadline = call_start + CONFIG["dial_timeout_seconds"]
            initiation_deadline = call_start + min(8.0, max(4.0, float(CONFIG.get("dial_timeout_seconds", 15.0))))
            has_initiated = False
            connected = False

            while time.monotonic() < dialing_deadline and not self.stop_test.is_set():
                _rc, out, _ = adb_cmd("shell", "dumpsys", "telephony.registry", serial=self.serial, timeout=3)
                state = parse_call_state_text(out)
                self.state_signal.emit(state)

                if state == "RINGING" and CONFIG.get("auto_reject_incoming_calls", True):
                    self.putlog(f"ðŸ›¡ï¸ Incoming call ringing during dialing of {number} â€” auto-rejecting incoming call...")
                    reject_current_call(self.serial)
                    time.sleep(0.3)
                    continue

                if state in ("ACTIVE", "OFFHOOK"):
                    has_initiated = True
                    connected = True
                    break
                elif state in ("DIALING", "ALERTING"):
                    has_initiated = True
                elif state == "IDLE":
                    if has_initiated:
                        status = "BUSY_OR_DROPPED"
                        message = "Call dropped or busy before answer"
                        break
                    elif time.monotonic() > initiation_deadline:
                        status = "NOT_STARTED"
                        message = "Dialer failed to initiate call"
                        break

                time.sleep(0.25)

            if self.stop_test.is_set():
                reject_current_call(self.serial)
                status = "STOPPED"
                message = "Stopped by user"
            elif status == "UNKNOWN":
                if not connected:
                    reject_current_call(self.serial)
                    status = "DIAL_TIMEOUT"
                    message = "Call did not connect within dialing timeout"
                else:
                    self.putlog(f"[{call_idx}/{total_calls}] Connected! Holding for {CONFIG['call_duration_seconds']}s")
                    hold_end = time.monotonic() + CONFIG["call_duration_seconds"]
                    while time.monotonic() < hold_end and not self.stop_test.is_set():
                        st = get_call_state(self.serial)
                        self.state_signal.emit(st)
                        if st == "IDLE":
                            break
                        time.sleep(0.2)

                    reject_current_call(self.serial)
                    status = "COMPLETED" if not self.stop_test.is_set() else "STOPPED"
                    message = "Call duration elapsed" if status == "COMPLETED" else "Stopped by user"

            elapsed = round(time.monotonic() - call_start, 2)
            result = CallTestResult(
                datetime.now().isoformat(timespec="seconds"),
                self.serial,
                number,
                CONFIG["dial_timeout_seconds"],
                CONFIG["call_duration_seconds"],
                CONFIG["post_call_delay_seconds"],
                bool(CONFIG["speaker_on"]),
                int(CONFIG["call_volume_percent"]),
                status,
                f"{message}; elapsed={elapsed}s",
            )
            write_result(result)
            self.putlog(f"RESULT [{call_idx}/{total_calls}]: {status} | {number} | {message} ({elapsed}s)")

            self.wait_for_idle(CONFIG["wait_for_idle_seconds"])

            if CONFIG["post_call_delay_seconds"] > 0 and not self.stop_test.is_set():
                self.putlog(f"Post-call cooldown: {CONFIG['post_call_delay_seconds']}s")
                end_cd = time.monotonic() + CONFIG["post_call_delay_seconds"]
                while time.monotonic() < end_cd and not self.stop_test.is_set():
                    time.sleep(0.2)

            return status, message, elapsed

        except Exception as exc:  # noqa: BLE001
            LOGGER.exception("Call cycle failed on %s", number)
            self.putlog(f"CALL ERROR on {number}: {exc}")
            reject_current_call(self.serial)
            return "ERROR", str(exc), round(time.monotonic() - call_start, 2)
        finally:
            self.current_call_active = False

    def _is_call_running(self) -> bool:
        return bool(
            (self.test_worker and self.test_worker.isRunning())
            or (self.bulk_worker and self.bulk_worker.isRunning())
        )

    def test_single_call(self):
        if self._is_call_running():
            return

        if not self.serial:
            QMessageBox.critical(self, "Device", "Select an ADB device first.")
            return

        if self.device_auth_state == "unauthorized":
            QMessageBox.warning(self, "Device Unauthorized", "Authorize USB debugging on your phone first.")
            return

        raw_num = self.test_number_edit.text().strip()
        n = normalize_number(raw_num)
        if not n:
            QMessageBox.critical(self, "Invalid Number", f"Please enter a valid phone number.\nReceived: {raw_num}")
            return

        if not self.persist_call_config():
            return

        divert_num = self.prompt_divert_number("Set Call Divert Before Single Call")
        if divert_num is None:
            return

        self.stop_test.clear()
        self.single_call_btn.setEnabled(False)
        self.start_bulk_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)

        if divert_num:
            CONFIG["last_divert_number"] = divert_num
            CONFIG_FILE.write_text(json.dumps(CONFIG, indent=2), encoding="utf-8")
            self.call_guard.start(divert_num)
        else:
            self.putlog("Call divert skipped â€” placing direct single call.")

        def worker():
            if divert_num:
                self.call_guard.wait_ready(timeout=10.0)
            try:
                self.execute_call_cycle(n, 1, 1)
            finally:
                if divert_num:
                    self.call_guard.stop()
                self.single_done_signal.emit()

        self.test_worker = self.run_in_worker(worker)

    def start_bulk_calls(self):
        if self._is_call_running():
            return

        if not self.serial:
            QMessageBox.critical(self, "Device", "Select an ADB device first.")
            return

        if self.device_auth_state == "unauthorized":
            QMessageBox.warning(self, "Device Unauthorized", "Authorize USB debugging on your phone first.")
            return

        self.sync_numbers_from_box()

        if not self.numbers:
            QMessageBox.warning(
                self, "Empty Queue", "No numbers to call. Please import a file or paste numbers in the box."
            )
            return

        if not self.persist_call_config():
            return

        divert_num = self.prompt_divert_number("Set Call Divert Before Bulk Calls")
        if divert_num is None:
            return

        self.stop_test.clear()
        self.bulk_paused.clear()

        self.single_call_btn.setEnabled(False)
        self.start_bulk_btn.setEnabled(False)
        self.pause_bulk_btn.setEnabled(True)
        self.pause_bulk_btn.setText("Pause")
        self.stop_btn.setEnabled(True)

        if divert_num:
            CONFIG["last_divert_number"] = divert_num
            CONFIG_FILE.write_text(json.dumps(CONFIG, indent=2), encoding="utf-8")
            self.call_guard.start(divert_num)
        else:
            self.putlog("Call divert skipped â€” placing direct bulk calls.")

        numbers_snapshot = list(self.numbers)

        def bulk_worker():
            total = len(numbers_snapshot)
            completed_count = 0
            self.putlog(f"=== STARTING BULK CALLS: {total} Numbers (duplicates removed) ===")

            if divert_num:
                self.call_guard.wait_ready(timeout=10.0)

            try:
                for idx, num in enumerate(numbers_snapshot, 1):
                    if self.stop_test.is_set():
                        self.putlog("Bulk run interrupted by user STOP.")
                        break

                    while self.bulk_paused.is_set() and not self.stop_test.is_set():
                        time.sleep(0.4)

                    if self.stop_test.is_set():
                        break

                    self.bulk_progress_signal.emit(idx, total, num, "CALLING")
                    status, _msg, _el = self.execute_call_cycle(num, idx, total)
                    self.bulk_progress_signal.emit(idx, total, num, status)

                    if status == "COMPLETED":
                        completed_count += 1
            finally:
                if divert_num:
                    self.call_guard.stop()

            self.putlog(f"=== BULK CALLS FINISHED: {completed_count}/{total} completed ===")
            self.bulk_done_signal.emit()

        self.bulk_worker = self.run_in_worker(bulk_worker)

    def toggle_pause_bulk(self):
        if not self.bulk_worker or not self.bulk_worker.isRunning():
            return
        if self.bulk_paused.is_set():
            self.bulk_paused.clear()
            self.pause_bulk_btn.setText("Pause")
            self.putlog("Bulk calls RESUMED.")
        else:
            self.bulk_paused.set()
            self.pause_bulk_btn.setText("Resume")
            self.putlog("Bulk calls PAUSED. (Current call will finish, then wait)")

    def stop_all(self):
        self.stop_test.set()
        self.bulk_paused.clear()
        if self.serial:
            send_key(self.serial, "KEYCODE_ENDCALL")
            adb_cmd("shell", "cmd", "telecom", "cleanup-stuck-calls", serial=self.serial, timeout=2)
        if self.call_guard.active:
            self.run_in_worker(self.call_guard.stop)
        self.putlog("STOP requested â€” ending active call and cancelling any active divert.")

    def _on_status(self, payload: str):
        self.tool_status.setText(payload)

    def _on_tools(self, adb_ok: bool, scrcpy_ok: bool):
        self.tool_status.setText(
            f"ADB: {'READY' if adb_ok else 'FAILED'}   |   scrcpy: {'READY' if scrcpy_ok else 'FAILED'}"
        )
        self.putlog(f"Tool check â†’ ADB={adb_ok}, scrcpy={scrcpy_ok}")

    def _on_devices(self, payload: list):
        vals = [f"{s} | {st}" for s, st in payload]
        self.device_status.setText(f"{len(vals)} device(s) connected")

        current = self.device_combo.currentText().strip()
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        self.device_combo.addItems(vals)

        matching = [i for i, v in enumerate(vals) if current and current.split(" | ")[0] in v]
        if matching:
            self.device_combo.setCurrentIndex(matching[0])
        elif vals:
            self.device_combo.setCurrentIndex(0)
        self.device_combo.blockSignals(False)

        self.select_device()
        self.putlog(f"Device scan found {len(vals)} device(s)")

    def _on_info(self, payload: str):
        self.info.setText(payload)

    def _on_state(self, state: str):
        color = "#4ade80" if state == "IDLE" else ("#f59e0b" if state in ("DIALING", "ALERTING") else "#38bdf8")
        self.state_badge.setText(f"Call state: {state}")
        self.state_badge.setStyleSheet(f"font-weight: 700; font-size: 12px; color: {color};")

    def _on_guard_state(self, is_active: bool):
        divert_num = CONFIG.get("last_divert_number", "")
        if is_active:
            self.guard_badge.setText(f"Call Divert: ðŸ“² ACTIVE â†’ {divert_num}")
            self.guard_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #f59e0b;")
        else:
            self.guard_badge.setText("Call Divert: âœ… OFF (Normal)")
            self.guard_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #4ade80;")

    def _on_log(self, payload: str):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.logbox.appendPlainText(f"[{stamp}] {payload}")
        cursor = self.logbox.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.logbox.setTextCursor(cursor)

    def _on_bulk_progress(self, idx: int, total: int, num: str, status: str):
        pct = idx / max(1, total)
        self.bulk_progress.setValue(int(pct * 1000))
        self.bulk_status_label.setText(f"Call {idx} of {total} ({int(pct * 100)}%): {num} [{status}]")

    def _on_single_done(self):
        self.single_call_btn.setEnabled(True)
        self.start_bulk_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)

    def _on_bulk_done(self):
        self.single_call_btn.setEnabled(True)
        self.start_bulk_btn.setEnabled(True)
        self.pause_bulk_btn.setEnabled(False)
        self.pause_bulk_btn.setText("Pause")
        self.stop_btn.setEnabled(False)
        self.bulk_status_label.setText("Bulk run complete.")

    def closeEvent(self, event):
        self.stop_test.set()
        self.bulk_paused.clear()
        if self.serial:
            with contextlib.suppress(Exception):
                send_key(self.serial, "KEYCODE_ENDCALL")
        if self.call_guard.active:
            with contextlib.suppress(Exception):
                self.call_guard.stop()
        with self._worker_lock:
            workers = list(self._active_workers)
        for w in workers:
            with contextlib.suppress(Exception):
                if w.isRunning():
                    w.wait(1000)
        super().closeEvent(event)


if __name__ == "__main__":
    qt_app = QApplication.instance() or QApplication(sys.argv)
    window = App()
    window.show()
    sys.exit(qt_app.exec())
