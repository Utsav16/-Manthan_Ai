"""CI check of a fresh install made by get.ps1 / get.sh: the exact path a user takes.

Runs the installed copy (not the checkout): doctor, sample data, Ratna/Vish, an offline
question, launcher files, and (with --window) opens the real window and checks it booted."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HOME = Path.home()
if os.name == "nt":
    VPY = Path(os.environ["LOCALAPPDATA"]) / "Manthan" / "venv" / "Scripts" / "python.exe"
else:
    VPY = HOME / ".manthan" / "app" / "venv" / "bin" / "python"
failures: list[str] = []


def run(*args: str, timeout: int = 300) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", OLLAMA_HOST="127.0.0.1:9")  # no model: offline mode
    proc = subprocess.run([str(VPY), "-m", "manthan", *args], capture_output=True, text=True, encoding="utf-8",
                          env=env, timeout=timeout)
    print(f"$ manthan {' '.join(args)}  -> exit {proc.returncode}")
    print(proc.stdout[-3000:])
    if proc.stderr.strip():
        print("stderr:", proc.stderr[-2000:])
    return proc


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    if not ok:
        failures.append(name + (f": {detail}" if detail else ""))


def main() -> int:
    check("installed python exists", VPY.exists(), str(VPY))
    d = run("doctor", "--json")
    data = json.loads(d.stdout or "{}")
    bad = [c["check"] for c in data.get("checks", []) if not c["ok"] and c["check"].startswith(("Python", "package", "SQLite"))]
    check("doctor: python and packages", d.returncode == 0 and not bad, ", ".join(bad))
    check("sample data loads", run("sample").returncode == 0)
    v = run("insights", "--vish")
    check("Vish finds the planted problems", "duplicate rows" in v.stdout and "suspicious value" in v.stdout)
    a = run("ask", "--json", "What did the dairy say about milk prices?")
    try:
        ans = json.loads(a.stdout)
        check("offline question returns passages", ans["meta"]["kind"] == "offline"
              and ans["meta"]["sources"][0]["file"].startswith("supplier_call"))
    except (ValueError, KeyError, IndexError) as exc:
        check("offline question returns passages", False, str(exc))
    if os.name == "nt":
        start = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Manthan.lnk"
        check("Start menu shortcut", start.exists(), str(start))
        shim = Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "WindowsApps" / "manthan.cmd"
        check("manthan command", shim.exists(), str(shim))
    elif sys.platform == "darwin":
        check("Manthan.app launcher", (HOME / "Applications" / "Manthan.app" / "Contents" / "Info.plist").exists())
        check("manthan command", (HOME / ".local" / "bin" / "manthan").exists())
    else:
        check("desktop launcher", (HOME / ".local" / "share" / "applications" / "manthan.desktop").exists())
        check("manthan command", (HOME / ".local" / "bin" / "manthan").exists())
    if "--window" in sys.argv:
        w = run("--smoke-window", timeout=180)
        check("the window opens and the UI boots", w.returncode == 0 and '"ok": true' in w.stdout, w.stdout[-300:])
    if failures:
        print("\n".join(f"::error title=install smoke::{f}" for f in failures))
        return 1
    print("::notice title=install smoke::all checks passed on " + sys.platform)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
