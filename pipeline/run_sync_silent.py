#!/usr/bin/env python3
"""Silent wrapper for Windows Task Scheduler (writes bounded log, zero console window)."""
from __future__ import annotations

import datetime
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "pipeline" / "auto_sync.log"
SYNC = ROOT / "pipeline" / "sync_all.py"


def main() -> int:
    py = sys.executable
    if py.lower().endswith("pythonw.exe"):
        cand = Path(py).with_name("python.exe")
        if cand.is_file():
            py = str(cand)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    header = f"\n=== Auto-sync run {datetime.datetime.now().isoformat(timespec='seconds')} ===\n"
    proc = subprocess.run(
        [py, "-X", "utf8", "-u", str(SYNC), "--shards", "25", "--sync-bot-cache", "--push"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=flags,
    )
    prev = LOG.read_text(encoding="utf-8", errors="replace") if LOG.exists() else ""
    combined = (prev[-40000:] + header + (proc.stdout or "") + f"exit_code={proc.returncode}\n")
    LOG.write_text(combined, encoding="utf-8")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
