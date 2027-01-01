"""Paths, settings and machine facts (RAM, locale) used to pick sensible defaults."""

from __future__ import annotations

import json
import locale
import os
import platform
import subprocess
import sys
import threading
from pathlib import Path

# Models Manthan knows how to recommend. Sizes are the Ollama download sizes.
CHAT_MODELS = [
    {"name": "qwen3:4b-instruct-2507-q4_K_M", "label": "Qwen3 4B (smart)", "size_gb": 2.5, "min_ram_gb": 12},
    {"name": "qwen3:1.7b", "label": "Qwen3 1.7B (fast, light)", "size_gb": 1.4, "min_ram_gb": 6},
    {"name": "qwen3:8b", "label": "Qwen3 8B (best, needs 16 GB+)", "size_gb": 5.2, "min_ram_gb": 20},
]
EMBED_MODELS = [
    {"name": "nomic-embed-text", "label": "Nomic Embed (English, fast)", "size_gb": 0.27},
    {"name": "embeddinggemma", "label": "EmbeddingGemma (100+ languages)", "size_gb": 0.62},
]

DEFAULTS: dict = {
    "chat_model": "",            # chosen on first run from RAM (see recommended_chat_model)
    "embed_model": "nomic-embed-text",
    "ollama_url": "",            # empty = OLLAMA_HOST or http://127.0.0.1:11434
    "num_ctx": 8192,
    "temperature": 0.2,
    "top_k": 4,
    "theme": "auto",             # auto | light | dark
    "number_style": "auto",      # auto | indian | international
    "watch_seconds": 20,
    "max_file_mb": 60,
    "start_ollama": True,        # start `ollama serve` if it is not running
}


def home() -> Path:
    """Folder that holds everything Manthan stores (index, chats, memory, logs)."""
    custom = os.environ.get("MANTHAN_HOME")
    path = Path(custom).expanduser() if custom else Path.home() / ".manthan"
    path.mkdir(parents=True, exist_ok=True)
    return path


def package_dir() -> Path:
    return Path(__file__).resolve().parent


def total_ram_gb() -> float:
    """Total physical memory in GB, without extra dependencies. 0 if unknown."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return stat.ullTotalPhys / 1024**3
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5)
            return int(out.stdout.strip()) / 1024**3
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / 1024**2
    except Exception:
        pass
    return 0.0


def recommended_chat_model(ram_gb: float | None = None) -> str:
    """Pick the biggest model that fits comfortably in this machine's memory."""
    ram = total_ram_gb() if ram_gb is None else ram_gb
    if ram and ram < 12:
        return "qwen3:1.7b"
    return "qwen3:4b-instruct-2507-q4_K_M"


def detect_number_style() -> str:
    """'indian' (12,34,567 and lakh/crore) for Indian locales, else 'international'."""
    names = []
    try:
        if sys.platform == "win32":
            import ctypes

            buf = ctypes.create_unicode_buffer(85)
            if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 85):
                names.append(buf.value)
        names.append(locale.getlocale()[0] or "")
        names.append(os.environ.get("LANG", ""))
    except Exception:
        pass
    joined = " ".join(n for n in names if n).lower()
    return "indian" if ("-in" in joined or "_in" in joined or "india" in joined) else "international"


class Settings:
    """Small JSON settings file with thread-safe get/set."""

    def __init__(self, path: Path | None = None):
        self.path = path or home() / "settings.json"
        self._lock = threading.RLock()
        self._data = dict(DEFAULTS)
        if self.path.exists():
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(stored, dict):
                    self._data.update({k: v for k, v in stored.items() if k in DEFAULTS})
            except (OSError, ValueError):
                pass
        if not self._data.get("chat_model"):
            self._data["chat_model"] = recommended_chat_model()
        if self._data.get("number_style") == "auto":
            self._resolved_style = detect_number_style()
        else:
            self._resolved_style = self._data["number_style"]

    def get(self, key: str):
        with self._lock:
            return self._data.get(key, DEFAULTS.get(key))

    def set(self, key: str, value) -> None:
        if key not in DEFAULTS:
            raise KeyError(f"unknown setting: {key}")
        with self._lock:
            default = DEFAULTS[key]
            if isinstance(default, bool):
                value = bool(value)
            elif isinstance(default, int):
                value = int(value)
            elif isinstance(default, float):
                value = float(value)
            self._data[key] = value
            if key == "number_style":
                self._resolved_style = detect_number_style() if value == "auto" else value
            self.save()

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)

    def all(self) -> dict:
        with self._lock:
            return dict(self._data)

    @property
    def number_style(self) -> str:
        return self._resolved_style

    @property
    def ollama_url(self) -> str:
        url = (self.get("ollama_url") or "").strip()
        if url:
            return url.rstrip("/")
        return ollama_url_from_env()


def ollama_url_from_env() -> str:
    """Honour OLLAMA_HOST like the ollama CLI does; default to loopback."""
    host = os.environ.get("OLLAMA_HOST", "").strip()
    if not host:
        return "http://127.0.0.1:11434"
    if "://" not in host:
        host = "http://" + host
    scheme, rest = host.split("://", 1)
    rest = rest.rstrip("/")
    hostname = rest
    if rest.startswith("["):  # IPv6 literal
        hostname = rest.split("]")[0] + "]"
        port = rest[len(hostname) + 1:] if rest[len(hostname):].startswith(":") else ""
    elif ":" in rest:
        hostname, port = rest.rsplit(":", 1)
    else:
        port = ""
    if hostname in ("", "0.0.0.0"):
        hostname = "127.0.0.1"
    return f"{scheme}://{hostname}:{port or '11434'}"


def machine_summary() -> dict:
    return {
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "ram_gb": round(total_ram_gb(), 1),
        "machine": platform.machine(),
    }


def prefers_day_first() -> bool:
    """Dates like 03/04/2025: day first everywhere except US locales."""
    names = [os.environ.get("LANG", ""), locale.getlocale()[0] or ""]
    if sys.platform == "win32":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(85)
            if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 85):
                names.append(buf.value)
        except Exception:
            pass
    joined = " ".join(names).lower().replace("-", "_")
    return "en_us" not in joined and "united states" not in joined
