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
    else:
        # Upstream raymondwrw is behind/stalled: run our autonomous incremental S10 builder
        # using the lightweight E:-drive `.local_build/venv` so season10*.json stays daily-fresh!
        inc_script = root / "pipeline" / "incremental_season10.py"
        inc_py = root / ".local_build" / "venv" / "Scripts" / "python.exe"
        if inc_script.is_file() and inc_py.is_file():
            try:
                run_step([str(inc_py), "-X", "utf8", "-u", str(inc_script)], cwd=root)
            except Exception as exc:
                print(f"[sync_all] Incremental S10 build warning (continuing with existing data): {exc}", flush=True)

    s10 = json.loads((data_dir / "season10.json").read_text(encoding="utf-8"))
    gen = (s10.get("meta") or {}).get("generated") or "unknown"
    print(f"[sync_all] Active season10.json generated={gen}, selfRecords={(s10.get('meta') or {}).get('selfRecords')}", flush=True)

    # 2. Rebuild meta_s10_fixed.json from latest HuggingFace replay shards
    run_step([py, "-X", "utf8", "-u", str(root / "pipeline" / "build_meta_s10.py"), "--shards", str(args.shards)], cwd=root)

    # 3. Patch local season10_builds.json fallback mirror with empty normal-attack slots + replays
    run_step([py, "-X", "utf8", "-u", str(root / "pipeline" / "patch_builds_empty_slots.py")], cwd=root)

    # 4. Sync local assistant bot_runtime cache (meta_s10_fixed.json + season10 snapshot if newer)
    if args.sync_bot_cache and DEFAULT_BOT_RUNTIME_META.parent.is_dir():
        tmp = DEFAULT_BOT_RUNTIME_META.with_suffix(".json.tmp")
        shutil.copy2(data_dir / "meta_s10_fixed.json", tmp)
        os.replace(tmp, DEFAULT_BOT_RUNTIME_META)
        print(f"[sync_all] Synced local assistant cache: {DEFAULT_BOT_RUNTIME_META}", flush=True)
        try:
            import hashlib, re, time as _time
            cache_dir = DEFAULT_BOT_RUNTIME_META.parent
            ptr_path = cache_dir / "current.json"
            cur_gen = ""
            if ptr_path.is_file():
                cur_gen = str((json.loads(ptr_path.read_text(encoding="utf-8")) or {}).get("generated") or "")
            if gen and gen != "unknown" and gen > cur_gen:
                snap_name = f"snapshot_{int(_time.time())}_auto_yxp_stats"
                snap_dir = cache_dir / "snapshots" / snap_name
                snap_dir.mkdir(parents=True, exist_ok=False)
                now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                fmeta = {}
                for fn in UPSTREAM_FILES:
                    dst = snap_dir / fn
                    shutil.copy2(data_dir / fn, dst)
                    raw = dst.read_bytes()
                    fmeta[fn] = {
                        "url": f"https://hhjjkkfirst1.github.io/yxp-stats/data/{fn}",
                        "bytes": len(raw),
                        "sha256": hashlib.sha256(raw).hexdigest().upper(),
                        "etag": None,
                        "last_modified": now_iso,
                    }
                b_head = (snap_dir / "season10_builds.json").read_bytes()[:4096].decode("utf-8", errors="ignore")
                f_head = (snap_dir / "season10_fates.json").read_bytes()[:65536].decode("utf-8", errors="ignore")
                bv = int(re.search(r'"v"\s*:\s*(\d+)', b_head).group(1))
                fv = int(re.search(r'"v"\s*:\s*(\d+)', f_head).group(1))
                manifest = {
                    "source": "https://hhjjkkfirst1.github.io/yxp-stats",
                    "fetched_at_utc": now_iso,
                    "include_cards": False,
                    "season": (s10.get("meta") or {}).get("season", 10),
                    "generated": gen,
                    "self_records": (s10.get("meta") or {}).get("selfRecords"),
                    "build_schema_version": bv,
                    "selection_schema_version": fv,
                    "files": fmeta,
                }
                (snap_dir / "source_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                ptmp = ptr_path.with_suffix(".json.tmp")
                ptmp.write_text(json.dumps({"snapshot": snap_name, "season": 10, "generated": gen, "fetched_at_utc": now_iso}, ensure_ascii=False), encoding="utf-8")
                os.replace(ptmp, ptr_path)
                # Keep only latest 2 snapshots so bot_runtime never bloats on disk
                snaps = sorted((p for p in (cache_dir / "snapshots").iterdir() if p.is_dir() and p.name.startswith("snapshot_")), key=lambda p: p.stat().st_mtime, reverse=True)
                for old_s in snaps[2:]:
                    shutil.rmtree(old_s, ignore_errors=True)
                print(f"[sync_all] Published local assistant snapshot: {snap_name} (generated={gen})", flush=True)
        except Exception as exc:
            print(f"[sync_all] Local snapshot sync warning: {exc}", flush=True)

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
