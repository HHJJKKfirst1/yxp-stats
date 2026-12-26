#!/usr/bin/env python3
"""Autonomous incremental S10 full-season stats builder for HHJJKKfirst1/yxp-stats.

Reads preserved compacted weekly periods in `.local_build/upstream/data/daily/s10/`,
discovers only newly arrived shards from public HuggingFace `sharpobject/yxp_replays`
(supporting `archives/XX/<sid>.tar.zst` and `codeId` fallback when `gameId` is absent),
converts only the active tail Parquet chunk(s), rebuilds only uncovered days, compacts
finished weeks, auto-prunes already-compacted Parquet chunks to keep disk footprint tiny,
and outputs fresh `data/season10.json`, `data/season10_builds.json`, `data/season10_fates.json`.
"""
from __future__ import annotations

import concurrent.futures
import datetime
import json
import os
from pathlib import Path
import sys
import time
from collections import defaultdict

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
LB = ROOT / ".local_build"
UPSTREAM = LB / "upstream"
LOCAL_PQ = LB / "local_parquet"
OUTDIR = ROOT / "data"
TABLES = ("games", "players", "rounds", "names")
SRC_REPO = "sharpobject/yxp_replays"


def _discover_new_shards(min_shard_exclusive: int) -> dict[int, str]:
    from huggingface_hub import HfApi
    api = HfApi()
    found: dict[int, str] = {}
    try:
        dirs = [
            f.path for f in api.list_repo_tree(SRC_REPO, path_in_repo="archives", repo_type="dataset")
            if getattr(f, "path", "").startswith("archives/")
        ]
        # Only inspect archive buckets whose numeric prefix can exceed min_shard_exclusive
        min_bucket = min_shard_exclusive // 1_000_000
        for dpath in sorted(dirs):
            tail = dpath.rsplit("/", 1)[-1]
            if tail.isdigit() and int(tail) < min_bucket:
                continue
            for item in api.list_repo_tree(SRC_REPO, path_in_repo=dpath, repo_type="dataset"):
                rel = getattr(item, "path", "")
                if not rel.endswith(".tar.zst"):
                    continue
                stem = os.path.basename(rel)[:-8]
                if stem.isdigit():
                    sid = int(stem)
                    if sid > min_shard_exclusive:
                        found[sid] = rel
    except Exception as exc:
        print(f"[inc_s10] shard discovery failed: {exc}", flush=True)
        raise
    return found


def _prune_compacted_chunks(covered_shards: set[str]) -> int:
    """Remove local Parquet chunks whose shards are 100% covered by compacted weekly periods."""
    manifest_dir = LOCAL_PQ / "manifest"
    if not manifest_dir.is_dir():
        return 0
    pruned = 0
    for mf in sorted(manifest_dir.glob("c*.json")):
        try:
            m = json.loads(mf.read_text(encoding="utf-8"))
            shards = [str(s) for s in (m.get("shards") or ())]
            if shards and all(s in covered_shards for s in shards):
                stem = mf.stem  # e.g. c706
                for t in TABLES:
                    p = LOCAL_PQ / t / f"{stem}.parquet"
                    if p.is_file():
                        p.unlink(missing_ok=True)
                mf.unlink(missing_ok=True)
                pruned += 1
                print(f"[inc_s10] pruned compacted chunk {stem} ({len(shards)} shards)", flush=True)
        except Exception:
            continue
    return pruned


def main() -> int:
    if not (UPSTREAM / "pipeline").is_dir() or not (UPSTREAM / "data" / "daily" / "s10").is_dir():
        print("[inc_s10] .local_build/upstream missing; skipping autonomous incremental build.", flush=True)
        return 0

    os.environ.setdefault("YXP_UID_KEY", "local_yxp_assistant_s10_snapshot_refresh_key_20261226_0123456789")
    os.environ["YXP_PROXY"] = str(UPSTREAM / "pipeline")
    os.environ["YXP_OUTDIR"] = str(OUTDIR)
    os.environ["YXP_PARQUET"] = str(LOCAL_PQ)
    os.environ["YXP_DAILY"] = str(UPSTREAM / "data" / "daily" / "s10")
    os.environ["YXP_SPLIT_VARIANTS"] = "1"
    os.environ["YXP_SKILL"] = "rank"

    sys.path.insert(0, str(UPSTREAM / "pipeline"))

    import duckdb
    import orjson
    import pyarrow as pa
    import requests
    import convert_to_parquet as ctp
    import season_builds as sb
    import daily_stats as ds

    # Windows-safe DuckDB combine_boards (normalize backslashes in filename)
    def _win_combine_boards(pids_refs, ref, mult=1):
        con = duckdb.connect()
        con.execute("SET threads TO 4")
        pf = pa.table({"pid": [p for p, _ in pids_refs],
                       "f": [0.5 ** ((ref - r) / sb.HALF_LIFE_MS) for _, r in pids_refs]})
        con.register("pf", pf)
        def files(name):
            return "[" + ",".join("'" + ds._p(p, name + ".parquet").replace("\\", "/") + "'" for p, _ in pids_refs) + "]"
        key = "kind, ch, ca, va, sub, cs"
        sums = ", ".join([f"sum({c})::INTEGER AS {c}" if c.startswith("r") else f"sum({c} * f) AS {c}"
                          for c in ds.BAND_COLS])
        def src(name):
            return (f"(SELECT t.*, pf.f FROM read_parquet({files(name)}, filename=true) t "
                    f"JOIN pf ON pf.pid = regexp_extract(replace(t.filename, '\\\\', '/'), '([^/]+)\\.{name}\\.parquet$', 1)) s")
        con.execute(f"""
            CREATE TEMP TABLE g AS
            SELECT * EXCLUDE rn FROM (
              SELECT *, row_number() OVER (PARTITION BY kind, ch, ca, va, sub
                                           ORDER BY w0 + w1 + w2 DESC, r0 + r1 + r2 DESC, cs) AS rn
              FROM (SELECT {key}, {sums} FROM {src('groups')} GROUP BY ALL))
            WHERE rn <= CASE WHEN kind = 1 THEN {ds.K_MBOARDS * mult}
                             WHEN sub <= 4 THEN {ds.K_BOARDS_EARLY * mult} ELSE {ds.K_BOARDS_LATE * mult} END""")
        con.execute(f"""
            CREATE TEMP TABLE v AS
            SELECT * EXCLUDE rn FROM (
              SELECT *, row_number() OVER (PARTITION BY {key}
                                           ORDER BY w0 + w1 + w2 DESC, r0 + r1 + r2 DESC, lay) AS rn
              FROM (SELECT {key}, lay, {sums} FROM {src('variants')} SEMI JOIN g USING ({key}) GROUP BY ALL))
            WHERE rn <= {ds.K_VARIANTS}""")
        con.execute(f"""
            CREATE TEMP TABLE l AS
            SELECT {key}, lay, list({{'s': slot, 'c': cid, 'n': n}} ORDER BY slot, cid) AS lv
            FROM (SELECT {key}, lay, u.s AS slot, u.c AS cid, sum(u.n)::INTEGER AS n
                  FROM (SELECT {key}, lay, unnest(lv) AS u FROM {src('variants')} SEMI JOIN v USING ({key}, lay))
                  GROUP BY ALL)
            GROUP BY ALL""")
        gt = ds._arrow(con.execute("SELECT * FROM g"))
        vt = ds._arrow(con.execute(f"SELECT v.*, l.lv FROM v LEFT JOIN l USING ({key}, lay)"))
        con.close()
        assert gt.num_rows > 0, "combine_boards returned 0 rows"
        return gt, vt

    ds.combine_boards = _win_combine_boards
    sb.PRUNE = False
    ds.load_families()

    periods = ds.list_periods()
    week_shards = {s for m in periods.values() if m["kind"] == "week" for s in m.get("shards", [])}
    week_days = {d for m in periods.values() if m["kind"] == "week" for d in m.get("days", {})}
    all_period_shards = {s for m in periods.values() for s in m.get("shards", [])}
    max_week_shard = max((int(s) for s in week_shards), default=35031000)
    max_known_shard = max((int(s) for s in all_period_shards), default=max_week_shard)

    print(f"[inc_s10] periods={len(periods)}, max_week_shard={max_week_shard}, max_known_shard={max_known_shard}", flush=True)

    # 1. Discover shards strictly newer than compacted weeks
    shard_paths = _discover_new_shards(max_week_shard)
    if not shard_paths:
        print("[inc_s10] No shards newer than compacted weeks.", flush=True)
        return 0
    latest_remote = max(shard_paths)
    if latest_remote <= max_known_shard and (OUTDIR / "season10.json").is_file():
        print(f"[inc_s10] Already up to date at shard {max_known_shard} (remote max={latest_remote}); skipping rebuild.", flush=True)
        _prune_compacted_chunks(week_shards)
        return 0

    # 2. Convert only tail chunks containing shards > max_week_shard that aren't already converted
    LOCAL_PQ.mkdir(parents=True, exist_ok=True)
    (LOCAL_PQ / "manifest").mkdir(parents=True, exist_ok=True)
    chunks: dict[int, list[tuple[str, str]]] = {}
    for sid in sorted(shard_paths):
        chunks.setdefault(ctp.chunk_key(sid), []).append((str(sid), shard_paths[sid]))

    session = requests.Session()
    session.headers["User-Agent"] = "yxp-stats-inc/1.0"

    def fetch_rel(rel_path: str) -> bytes:
        url = f"{ctp.BASE}/{rel_path}"
        for attempt in range(5):
            try:
                r = session.get(url, timeout=120)
                r.raise_for_status()
                return r.content
            except Exception:
                if attempt == 4:
                    raise
                time.sleep(2 * (attempt + 1))

    def convert_one(item: tuple[str, str]):
        sid, rel_path = item
        raw = fetch_rel(rel_path)
        chunk = ctp.Chunk()
        seen = kept = 0
        for b in ctp.iter_members(raw):
            seen += 1
            try:
                d = orjson.loads(b).get("data")
            except Exception:
                continue
            if not d or d.get("gameMode") != 3 or not (d.get("seasonMec") or 0) > 0 or not d.get("roundStats"):
                continue
            if not d.get("gameId"):
                cid = d.get("codeId")
                if cid is None:
                    continue
                d["gameId"] = f"code:{cid}"
            chunk.add_record(d, sid)
            kept += 1
        return sid, seen, kept, chunk.tables(sid)

    for key, items in sorted(chunks.items()):
        m_dst = LOCAL_PQ / "manifest" / f"c{key}.json"
        want_ids = sorted(sid for sid, _ in items)
        if m_dst.is_file():
            try:
                old = json.loads(m_dst.read_text(encoding="utf-8"))
                if sorted(str(x) for x in (old.get("shards") or ())) == want_ids:
                    print(f"[inc_s10] chunk c{key} already current ({len(want_ids)} shards)", flush=True)
                    continue
            except Exception:
                pass
        ct0 = time.time()
        w = ctp.ChunkWriter(str(LOCAL_PQ), f"c{key}")
        total_kept = 0
        for i in range(0, len(items), 10):
            wave = items[i:i + 10]
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
                results = list(ex.map(convert_one, wave))
            for _sid, _seen, kept, tables in results:
                w.add(tables)
                total_kept += kept
        w.close()
        m_dst.write_text(json.dumps({
            "format_version": ctp.FORMAT_VERSION,
            "chunk": key,
            "shards": want_ids,
            "uid_hashed": 1,
        }), encoding="utf-8")
        print(f"[inc_s10] converted chunk c{key}: {len(want_ids)} shards, {total_kept} ranked ({time.time()-ct0:.1f}s)", flush=True)

    # 3. Rebuild only new/changed days beyond compacted weeks
    src = sb._pq_source()
    days, shard_chunk = ds.plan_days(src)
    new_days = {}
    for d, info in sorted(days.items()):
        rem = [s for s in info["shards"] if s not in week_shards]
        if rem and d not in week_days:
            new_days[d] = {"shards": rem, "ref": info["ref"]}

    todo = [d for d in sorted(new_days) if (periods.get(f"d{d}") or {}).get("shards") != new_days[d]["shards"]]
    print(f"[inc_s10] rebuilding {len(todo)} days: {todo}", flush=True)
    for d in todo:
        ds.build_day(d, new_days[d], shard_chunk)
        periods[f"d{d}"] = ds.read_meta(f"d{d}")

    # 4. Compact any newly finished weeks and prune obsolete Parquet chunks
    if new_days:
        newest = datetime.date.fromisoformat(max(new_days))
        by_week = defaultdict(list)
        for pid, m in periods.items():
            if m["kind"] == "day":
                by_week[m["week"]].append(m)
        for week, ms in sorted(by_week.items()):
            if ds.week_last_day(week) + datetime.timedelta(days=ds.WEEK_GRACE_DAYS) < newest:
                ds.compact_week(week, sorted(ms, key=lambda m: m["day"]))
                for m in ms:
                    periods.pop(m["id"], None)
                periods[f"w{week}"] = ds.read_meta(f"w{week}")
                week_shards.update(periods[f"w{week}"].get("shards", []))

    _prune_compacted_chunks(week_shards)

    # 5. Combine all periods and write fresh season10*.json into data/
    t0 = time.time()
    T_REF = max(m["ref"] for m in periods.values())
    prs = sorted(((pid, m["ref"]) for pid, m in periods.items()), key=lambda x: x[0])
    ds.reset_state()
    sb.T_REF = T_REF
    ds.install_small(ds.merge_small(prs, T_REF))
    gt, vt = ds.combine_boards(prs, T_REF)
    ds.install_boards(gt, vt)
    print(f"[inc_s10] combined {len(prs)} periods (T_REF={datetime.datetime.fromtimestamp(T_REF/1000, datetime.timezone.utc).isoformat()}) in {time.time()-t0:.1f}s", flush=True)
    sb.write_output()
    print("[inc_s10] fresh season10*.json written!", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
