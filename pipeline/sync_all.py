#!/usr/bin/env python3
"""End-to-end autonomous sync for HHJJKKfirst1/yxp-stats:
1. Pull latest names.json, season10.json, season10_builds.json, season10_fates.json
   from upstream https://raymondwrw.github.io/yxp-card-stats/data/.
2. Run build_meta_s10.py against HuggingFace `sharpobject/yxp_replays` to rebuild
   data/meta_s10_fixed.json (preserving 0 = 普通攻击 empty slots + real gma... replays).
3. Run patch_builds_empty_slots.py to patch the local data/season10_builds.json mirror.
4. Optionally sync data/meta_s10_fixed.json to local Bubu assistant bot_runtime cache.
5. Optionally commit & push changes to origin/main (`--push`).
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

UPSTREAM_BASE = "https://raymondwrw.github.io/yxp-card-stats/data"
USER_AGENT = "yxp-stats-sync/1.1 (+https://github.com/HHJJKKfirst1/yxp-stats)"
UPSTREAM_FILES = (
    "names.json",
    "season10.json",
    "season10_builds.json",
    "season10_fates.json",
)
DEFAULT_BOT_RUNTIME_META = Path(
    r"e:\弈仙牌助手\yixianpai_bot_starter\dist\弈仙牌助手_步步推演_候选_20261116\bot_runtime\site_data_cache\meta_s10_fixed.json"
)


def download_atomic(url: str, dst: Path, timeout: int = 90) -> int:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    # Validate JSON before replacing
    json.loads(data.decode("utf-8"))
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dst)
    return len(data)


def run_step(cmd: list[str], cwd: Path) -> None:
    print(f"[sync_all] Running: {' '.join(cmd)}", flush=True)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    subprocess.run(cmd, cwd=str(cwd), env=env, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Full S10 stats & empty-slot mirror sync")
    parser.add_argument("--shards", type=int, default=25, help="Recent HuggingFace replay shards to scan")
    parser.add_argument("--push", action="store_true", help="Commit & push updated data to origin/main")
    parser.add_argument("--sync-bot-cache", action="store_true", help="Also copy meta_s10_fixed.json into local bot_runtime")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    data_dir = root / "data"
    py = sys.executable

    print(f"[sync_all] Started at {datetime.datetime.now().isoformat(timespec='seconds')}", flush=True)

    # 1. Pull upstream snapshots ONLY if local files are missing OR upstream is strictly newer
    local_s10_path = data_dir / "season10.json"
    local_records = 0
    local_gen = ""
    if local_s10_path.is_file():
        try:
            lm = (json.loads(local_s10_path.read_text(encoding="utf-8")).get("meta") or {})
            local_records = int(lm.get("selfRecords") or 0)
            local_gen = str(lm.get("generated") or "")
        except Exception:
            pass

    pull_upstream = not all((data_dir / fn).is_file() for fn in UPSTREAM_FILES)
    if not pull_upstream:
        try:
            req = urllib.request.Request(f"{UPSTREAM_BASE}/season10.json", headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                up_s10 = json.loads(resp.read().decode("utf-8"))
            um = up_s10.get("meta") or {}
            up_records = int(um.get("selfRecords") or 0)
            up_gen = str(um.get("generated") or "")
            if up_records > local_records or (up_records == local_records and up_gen > local_gen):
                pull_upstream = True
            else:
                print(
                    f"[sync_all] Keeping fresher local season10 data "
                    f"(local={local_records}@{local_gen} >= upstream={up_records}@{up_gen})",
                    flush=True,
                )
        except Exception as exc:
            print(f"[sync_all] Upstream check skipped ({exc}); using local season10 data.", flush=True)

    if pull_upstream:
        for fn in UPSTREAM_FILES:
            url = f"{UPSTREAM_BASE}/{fn}"
            size = download_atomic(url, data_dir / fn)
            print(f"[sync_all] Downloaded {fn}: {size:,} bytes", flush=True)

    s10 = json.loads((data_dir / "season10.json").read_text(encoding="utf-8"))
    gen = (s10.get("meta") or {}).get("generated") or "unknown"
    print(f"[sync_all] Active season10.json generated={gen}, selfRecords={(s10.get('meta') or {}).get('selfRecords')}", flush=True)

    # 2. Rebuild meta_s10_fixed.json from latest HuggingFace replay shards
    run_step([py, "-X", "utf8", "-u", str(root / "pipeline" / "build_meta_s10.py"), "--shards", str(args.shards)], cwd=root)

    # 3. Patch local season10_builds.json fallback mirror with empty normal-attack slots + replays
    run_step([py, "-X", "utf8", "-u", str(root / "pipeline" / "patch_builds_empty_slots.py")], cwd=root)

    # 4. Sync local assistant bot_runtime cache if requested or present
    if args.sync_bot_cache and DEFAULT_BOT_RUNTIME_META.parent.is_dir():
        tmp = DEFAULT_BOT_RUNTIME_META.with_suffix(".json.tmp")
        shutil.copy2(data_dir / "meta_s10_fixed.json", tmp)
        os.replace(tmp, DEFAULT_BOT_RUNTIME_META)
        print(f"[sync_all] Synced local assistant cache: {DEFAULT_BOT_RUNTIME_META}", flush=True)

    # 5. Optional git commit & push
    if args.push:
        run_step(["git", "add", "data/names.json", "data/season10.json", "data/season10_builds.json", "data/season10_fates.json", "data/meta_s10_fixed.json"], cwd=root)
        diff = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(root))
        if diff.returncode == 0:
            print("[sync_all] No data changes to push.", flush=True)
        else:
            ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            run_step(["git", "commit", "-m", f"chore(data): auto-sync S10 stats & fixed 8-slot boards ({ts})"], cwd=root)
            run_step(["git", "push", "origin", "main"], cwd=root)
            print("[sync_all] Pushed updated snapshot to origin/main.", flush=True)

    print("[sync_all] Done.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
