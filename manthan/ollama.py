"""Tiny Ollama client (standard library only) and a helper that starts/stops `ollama serve`.

Only talks to the Ollama server on this computer. Proxies are ignored on purpose:
corporate proxy settings must never route local model traffic elsewhere.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Iterator
from urllib.parse import urlparse

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class OllamaError(RuntimeError):
    pass


class OllamaDown(OllamaError):
    pass


class Cancelled(Exception):
    pass


class Ollama:
    def __init__(self, url: str = "http://127.0.0.1:11434"):
        self.url = url.rstrip("/")
        self._caps: dict[str, list[str]] = {}

    # ---- low level -------------------------------------------------------
    def _open(self, path: str, payload: dict | None = None, timeout: float = 30):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.url + path, data=data, method="POST" if data is not None else "GET",
            headers={"Content-Type": "application/json"},
        )
        try:
            return _OPENER.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            try:
                message = json.loads(body).get("error", body)
            except ValueError:
                message = body or str(exc)
            raise OllamaError(message) from None
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
            raise OllamaDown(f"Ollama is not reachable at {self.url} ({exc})") from None

    def _json(self, path: str, payload: dict | None = None, timeout: float = 30) -> dict:
        with self._open(path, payload, timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")

    def _stream(self, path: str, payload: dict, timeout: float, cancel: threading.Event | None) -> Iterator[dict]:
        resp = self._open(path, payload, timeout)
        try:
            for raw in resp:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                line = raw.strip()
                if not line:
                    continue
                item = json.loads(line.decode("utf-8"))
                if "error" in item:
                    raise OllamaError(item["error"])
                yield item
        finally:
            resp.close()

    # ---- status ----------------------------------------------------------
    def version(self) -> str | None:
        try:
            return self._json("/api/version", timeout=3).get("version")
        except OllamaError:
            return None

    def is_up(self) -> bool:
        return self.version() is not None

    def list_models(self) -> list[dict]:
        return self._json("/api/tags", timeout=10).get("models", [])

    def model_names(self) -> list[str]:
        try:
            return [m.get("name") or m.get("model") for m in self.list_models()]
        except OllamaError:
            return []

    @staticmethod
    def same_model(a: str, b: str) -> bool:
        def norm(x: str) -> str:
            x = x.strip().lower()
            return x if ":" in x else x + ":latest"
        return norm(a) == norm(b)

    def has_model(self, name: str, names: list[str] | None = None) -> bool:
        names = self.model_names() if names is None else names
        return any(self.same_model(name, n) for n in names)

    def capabilities(self, model: str) -> list[str]:
        if model not in self._caps:
            try:
                info = self._json("/api/show", {"model": model}, timeout=20)
                self._caps[model] = list(info.get("capabilities") or [])
            except OllamaError:
                return []
        return self._caps[model]

    def show(self, model: str) -> dict:
        return self._json("/api/show", {"model": model}, timeout=20)

    # ---- actions ---------------------------------------------------------
    def pull(self, model: str, on_progress: Callable[[dict], None] | None = None,
             cancel: threading.Event | None = None) -> None:
        for item in self._stream("/api/pull", {"model": model, "stream": True}, 3600, cancel):
            if on_progress:
                on_progress(item)

    def embed(self, model: str, texts: list[str], keep_alive: str = "30m") -> list[list[float]]:
        if not texts:
            return []
        out = self._json("/api/embed", {"model": model, "input": texts, "truncate": True,
                                        "keep_alive": keep_alive}, timeout=600)
        vectors = out.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise OllamaError("embedding response had the wrong shape")
        return vectors

    def chat_stream(self, model: str, messages: list[dict], *, tools: list[dict] | None = None,
                    think: bool | None = None, options: dict | None = None, fmt: dict | str | None = None,
                    keep_alive: str = "30m", cancel: threading.Event | None = None) -> Iterator[dict]:
        payload: dict = {"model": model, "messages": messages, "stream": True, "keep_alive": keep_alive}
        if tools:
            payload["tools"] = tools
        if fmt is not None:
            payload["format"] = fmt  # JSON schema: the reply is forced to match it
        if think is not None:
            payload["think"] = think
        if options:
            payload["options"] = options
        yield from self._stream("/api/chat", payload, 900, cancel)

    def warm(self, model: str) -> None:
        """Load a chat model into memory so the first answer starts faster."""
        self._json("/api/chat", {"model": model, "messages": [], "keep_alive": "30m"}, timeout=300)

    def unload(self, model: str) -> None:
        try:
            self._json("/api/chat", {"model": model, "messages": [], "keep_alive": 0}, timeout=30)
        except OllamaError:
            pass

    def running(self) -> list[dict]:
        try:
            return self._json("/api/ps", timeout=5).get("models", [])
        except OllamaError:
            return []


# ---- the server process ------------------------------------------------------

def find_ollama_binary() -> str | None:
    found = shutil.which("ollama")
    if found:
        return found
    home = Path.home()
    candidates: list[Path] = []
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        candidates += [local / "Programs" / "Ollama" / "ollama.exe",
                       Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Ollama" / "ollama.exe"]
    elif sys.platform == "darwin":
        candidates += [Path("/Applications/Ollama.app/Contents/Resources/ollama"),
                       home / "Applications" / "Ollama.app" / "Contents" / "Resources" / "ollama",
                       Path("/opt/homebrew/bin/ollama"), Path("/usr/local/bin/ollama")]
    else:
        candidates += [Path("/usr/local/bin/ollama"), Path("/usr/bin/ollama"),
                       home / ".local" / "bin" / "ollama", home / ".manthan" / "ollama" / "bin" / "ollama"]
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


class OllamaService:
    """Makes sure an Ollama server is reachable. Stops it on exit only if Manthan started it."""

    def __init__(self, client: Ollama, log_dir: Path):
        self.client = client
        self.log_dir = log_dir
        self.proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    @property
    def started_by_us(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def ensure_running(self, wait_seconds: float = 40) -> tuple[bool, str]:
        with self._lock:
            if self.client.is_up():
                return True, "running"
            binary = find_ollama_binary()
            if not binary:
                return False, "not-installed"
            parsed = urlparse(self.client.url)
            if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
                return False, "remote-down"
            env = dict(os.environ)
            env["OLLAMA_HOST"] = f"127.0.0.1:{parsed.port or 11434}"
            env.setdefault("OLLAMA_KEEP_ALIVE", "30m")
            env.setdefault("OLLAMA_FLASH_ATTENTION", "1")
            env.setdefault("OLLAMA_KV_CACHE_TYPE", "q8_0")
            env.setdefault("OLLAMA_NUM_PARALLEL", "1")
            env.setdefault("OLLAMA_MAX_LOADED_MODELS", "2")
            self.log_dir.mkdir(parents=True, exist_ok=True)
            log = open(self.log_dir / "ollama.log", "ab")
            kwargs: dict = {"stdout": log, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL, "env": env}
            if sys.platform == "win32":
                kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
            else:
                kwargs["start_new_session"] = True
            try:
                self.proc = subprocess.Popen([binary, "serve"], **kwargs)
            except OSError as exc:
                return False, f"could not start: {exc}"
            deadline = time.time() + wait_seconds
            while time.time() < deadline:
                if self.proc.poll() is not None:
                    return False, "exited (see ~/.manthan/logs/ollama.log)"
                if self.client.is_up():
                    return True, "started"
                time.sleep(0.5)
            return False, "timeout"

    def stop(self) -> None:
        if not self.started_by_us:
            return
        for model in self.client.running():
            self.client.unload(model.get("name") or model.get("model") or "")
        assert self.proc is not None
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.proc = None


def install_ollama(progress: Callable[[str], None]) -> tuple[bool, str]:
    """Install Ollama for the current user (no admin): winget or the official installer on Windows,
    the official app into ~/Applications on macOS. On Linux it needs sudo, so we only explain how."""
    import tempfile
    import zipfile

    if find_ollama_binary():
        return True, "already installed"
    if sys.platform == "win32":
        if shutil.which("winget"):
            progress("Installing Ollama with winget (about 1 GB)…")
            subprocess.run(["winget", "install", "-e", "--id", "Ollama.Ollama", "--silent",
                                   "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"],
                                  capture_output=True, text=True, creationflags=0x08000000)
            if find_ollama_binary():
                return True, "installed with winget"
            progress("winget did not finish; trying the official installer…")
        setup = Path(tempfile.gettempdir()) / "OllamaSetup.exe"
        progress("Downloading the official Ollama installer (about 1 GB)…")
        urllib.request.urlretrieve("https://ollama.com/download/OllamaSetup.exe", setup)
        progress("Running the installer…")
        subprocess.run([str(setup), "/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES"], creationflags=0x08000000)
        return (True, "installed") if find_ollama_binary() else (False, "the installer did not finish")
    if sys.platform == "darwin":
        target = Path.home() / "Applications"
        target.mkdir(exist_ok=True)
        archive = Path(tempfile.gettempdir()) / "Ollama-darwin.zip"
        progress("Downloading Ollama for macOS…")
        urllib.request.urlretrieve("https://ollama.com/download/Ollama-darwin.zip", archive)
        progress("Unpacking into ~/Applications…")
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(target)
        binary = target / "Ollama.app" / "Contents" / "Resources" / "ollama"
        if binary.exists():
            binary.chmod(0o755)
            return True, "installed in ~/Applications"
        return False, "could not unpack Ollama"
    return False, "On Linux run: curl -fsSL https://ollama.com/install.sh | sh  (it asks for your password)"
