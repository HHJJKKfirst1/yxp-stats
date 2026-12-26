#!/usr/bin/env python3
"""Build S10 Yi Xian meta rankings + fixed 8-slot boards (preserving empty 0 = 普通攻击 slots)
with verified real in-game `gma...` replay codes per board.

Sources:
1. Full-season character & character+career tier/placement statistics from S10 snapshot
   (1.88M+ self-records, recency-weighted Elo/placement stats).
2. Raw recent replay shards from HuggingFace `sharpobject/yxp_replays` (.tar.zst), keeping
   the exact 8-slot `usedCards` array INCLUDING `0` (empty normal-attack slots) and encoding
   top high-MMR winning matches into official in-game `gma...` replay codes.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import datetime
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Optional zstandard (used on Linux/CI); falls back to Windows native `tar` CLI if unavailable.
try:
    import zstandard  # type: ignore
except ImportError:
    zstandard = None

STATS_BASE = "https://raymondwrw.github.io/yxp-card-stats/data"
HF_API = "https://huggingface.co/api/datasets/sharpobject/yxp_replays"
HF_RESOLVE = "https://huggingface.co/datasets/sharpobject/yxp_replays/resolve/main"
USER_AGENT = "yxp-stats-pro/1.0 (+https://github.com/HHJJKKfirst1/yxp-stats)"

# Official ProjectUtils::EncryptRecordCode constants (verified against public TapTap codes)
RECORD_XOR_KEY = 1687851351370527
BASE36_CHARS = "0123456789abcdefghijklmnopqrstuvwxyz"


def _to_base36(n: int) -> str:
    if n <= 0:
        return "0"
    out = []
    while n > 0:
        out.append(BASE36_CHARS[n % 36])
        n //= 36
    return "".join(reversed(out))


def _reverse_after_first(n: int) -> int:
    s = str(n)
    return int(s[0] + s[1:][::-1])


def encrypt_record_code(code_id: int, rnd: int, battle_rank: int) -> str:
    """Encode (codeId, round, 0-based battleRank) into the official 10-char `gma...` replay code."""
    num = int(code_id) * 1000 + int(rnd) * 10 + int(battle_rank)
    return _to_base36(_reverse_after_first(num) ^ RECORD_XOR_KEY)


def base_card_id(cid: int) -> int:
    if not isinstance(cid, int) or cid <= 0:
        return 0
    return cid - ((cid // 10000) % 100) * 10000


def card_level(cid: int) -> int:
    if not isinstance(cid, int) or cid <= 0:
        return 0
    return ((cid // 10000) % 100) + 1


def fetch_bytes(url: str, timeout: int = 35) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_json(url: str, timeout: int = 35) -> dict:
    return json.loads(fetch_bytes(url, timeout=timeout).decode("utf-8"))


def load_card_names(s10_builds: dict, local_catalog_path: Path | None = None) -> dict[int, str]:
    """Build base_id -> Chinese card name lookup from season10_builds families (+ optional local catalog)."""
    id_to_name: dict[int, str] = {0: "普通攻击"}
    fams = s10_builds.get("families") or {}
    if isinstance(fams, dict):
        for _k, v in fams.items():
            if isinstance(v, dict):
                nm = v.get("zh") or v.get("name") or ""
                bid = v.get("id") or v.get("base_id")
                if isinstance(bid, int) and bid > 0 and nm:
                    id_to_name[base_card_id(bid)] = str(nm)
            elif isinstance(v, list) and len(v) >= 2:
                # [cn_name, sample_cid, ...]
                nm, cid = v[0], v[1]
                if isinstance(cid, int) and cid > 0 and nm:
                    id_to_name[base_card_id(cid)] = str(nm)
    elif isinstance(fams, list):
        for v in fams:
            if isinstance(v, dict):
                nm = v.get("zh") or v.get("name") or ""
                bid = v.get("id") or v.get("base_id")
                if isinstance(bid, int) and bid > 0 and nm:
                    id_to_name[base_card_id(bid)] = str(nm)
            elif isinstance(v, list) and len(v) >= 2 and isinstance(v[1], int):
                id_to_name[base_card_id(v[1])] = str(v[0])

    # Also merge from local baijia_catalog / card_id_map if provided
    if local_catalog_path and local_catalog_path.is_file():
        try:
            raw = json.loads(local_catalog_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                meta = raw.get("card_metadata") if "card_metadata" in raw else raw
                if isinstance(meta, dict):
                    for k, v in meta.items():
                        if str(k).isdigit():
                            cid = int(k)
                            nm = v.get("name") if isinstance(v, dict) else (v if isinstance(v, str) else "")
                            if nm and cid > 0:
                                id_to_name.setdefault(base_card_id(cid), str(nm))
        except Exception:
            pass
    return id_to_name


def _band_metrics(tier_entry: dict, band_keys: tuple[str, ...]) -> dict:
    """Aggregate weighted placement, 1st rate, top4 rate, games, and power score over selected bands."""
    g = 0.0
    graw = 0
    place = [0.0] * 8
    swr = 0.0
    swrp = 0.0
    for bk in band_keys:
        b = tier_entry.get(bk)
        if not isinstance(b, dict):
            continue
        g += float(b.get("g") or 0.0)
        graw += int(b.get("graw") or 0)
        swr += float(b.get("swr") or 0.0)
        swrp += float(b.get("swrp") or 0.0)
        pl = b.get("place") or []
        for i in range(min(8, len(pl))):
            place[i] += float(pl[i] or 0.0)
    ptot = sum(place)
    if ptot <= 0:
        return {"g": 0.0, "graw": 0, "avg_place": 0.0, "win1_rate": 0.0, "top4_rate": 0.0, "power": 0.0}
    avg_place = sum((i + 1) * place[i] for i in range(8)) / ptot
    win1 = place[0] / ptot
    top4 = sum(place[:4]) / ptot
    # Power score: 4.5 - avg_place scaled + top4/win1 balance (higher is stronger; 50 = neutral 4.5 avg place)
    # Elo-adjusted average place when swr>0: swrp/swr represents rating-weighted place
    adj_place = (swrp / swr) if swr > 0 else avg_place
    power = round(max(0.0, min(100.0, 50.0 + (4.5 - avg_place) * 18.0 + (win1 - 0.125) * 35.0)), 1)
    return {
        "g": round(g, 1),
        "graw": graw,
        "avg_place": round(avg_place, 2),
        "adj_place": round(adj_place, 2),
        "win1_rate": round(win1 * 100.0, 1),
        "top4_rate": round(top4 * 100.0, 1),
        "power": power,
    }


def compute_rankings(s10: dict, names: dict) -> dict:
    """Build character rankings & character+career(+variant) rankings for 6000+, 4000+, 3000+."""
    tiers = s10.get("tiers") or {}
    wc = s10.get("wc") or {}
    chars_meta = names.get("characters") or {}
    careers_meta = names.get("careers") or {}
    sects_meta = names.get("sects") or {}

    band_specs = {
        "6000": ("C",),
        "4000": ("B", "C"),
        "3000": ("A", "B", "C"),
    }

    char_rankings: dict[str, list[dict]] = {}
    combo_rankings: dict[str, list[dict]] = {}

    for band_name, band_keys in band_specs.items():
        # 1. Per (char_id, career_id) merged across variants AND per specific variant
        char_acc = defaultdict(lambda: {"g": 0.0, "graw": 0, "place": [0.0] * 8, "swr": 0.0, "swrp": 0.0, "combos": []})
        cc_acc = defaultdict(lambda: {"g": 0.0, "graw": 0, "place": [0.0] * 8, "swr": 0.0, "swrp": 0.0, "variants": []})

        for bkey, tdata in tiers.items():
            if not isinstance(tdata, dict):
                continue
            head, variant = (bkey.split("|", 1) + [""])[:2]
            if "_" not in head:
                continue
            cid_s, car_s = head.split("_", 1)
            if not (cid_s.isdigit() and car_s.isdigit()) or int(car_s) <= 0:
                continue
            m = _band_metrics(tdata, band_keys)
            if m["graw"] <= 0:
                continue

            # Accumulate raw weighted sums into character and (char, career)
            for acc_target in (char_acc[cid_s], cc_acc[(cid_s, car_s)]):
                for bk in band_keys:
                    b = tdata.get(bk)
                    if not isinstance(b, dict):
                        continue
                    acc_target["g"] += float(b.get("g") or 0.0)
                    acc_target["graw"] += int(b.get("graw") or 0)
                    acc_target["swr"] += float(b.get("swr") or 0.0)
                    acc_target["swrp"] += float(b.get("swrp") or 0.0)
                    pl = b.get("place") or []
                    for i in range(min(8, len(pl))):
                        acc_target["place"][i] += float(pl[i] or 0.0)

            wc_row = (wc.get(bkey) or {}).get(band_name)
            r5_wr = round(float(wc_row[2]) * 100.0, 1) if isinstance(wc_row, list) and len(wc_row) >= 3 and wc_row[2] else None
            cc_acc[(cid_s, car_s)]["variants"].append({
                "key": bkey,
                "variant": variant or "主线",
                "g": m["g"],
                "graw": m["graw"],
                "avg_place": m["avg_place"],
                "win1_rate": m["win1_rate"],
                "top4_rate": m["top4_rate"],
                "r5_wr": r5_wr,
                "power": m["power"],
            })

        # Finalize character+career combos
        combos = []
        min_g = 8.0 if band_name == "6000" else (20.0 if band_name == "4000" else 30.0)
        for (cid_s, car_s), acc in cc_acc.items():
            ptot = sum(acc["place"])
            if ptot <= 0 or acc["g"] < min_g:
                continue
            avg_p = sum((i + 1) * acc["place"][i] for i in range(8)) / ptot
            win1 = acc["place"][0] / ptot
            top4 = sum(acc["place"][:4]) / ptot
            power = round(max(0.0, min(100.0, 50.0 + (4.5 - avg_p) * 18.0 + (win1 - 0.125) * 35.0)), 1)
            cinfo = chars_meta.get(cid_s) or {}
            sect_id = int(cinfo.get("sect") or (int(cid_s[0]) if cid_s else 0))
            variants_sorted = sorted(acc["variants"], key=lambda x: (-x["g"], x["avg_place"]))
            row = {
                "key": f"{cid_s}_{car_s}",
                "char_id": int(cid_s),
                "char_name": cinfo.get("zh") or cid_s,
                "sect_id": sect_id,
                "sect_name": (sects_meta.get(str(sect_id)) or {}).get("zh") or f"门派{sect_id}",
                "career_id": int(car_s),
                "career_name": (careers_meta.get(car_s) or {}).get("zh") or f"副职{car_s}",
                "g": round(acc["g"], 1),
                "graw": acc["graw"],
                "avg_place": round(avg_p, 2),
                "win1_rate": round(win1 * 100.0, 1),
                "top4_rate": round(top4 * 100.0, 1),
                "power": power,
                "variants": variants_sorted[:6],
            }
            combos.append(row)
            char_acc[cid_s]["combos"].append(row)

        combos.sort(key=lambda r: (r["avg_place"], -r["win1_rate"], -r["g"]))
        for idx, r in enumerate(combos, 1):
            r["rank"] = idx
        combo_rankings[band_name] = combos

        # Finalize character rankings
        crows = []
        for cid_s, acc in char_acc.items():
            ptot = sum(acc["place"])
            if ptot <= 0:
                continue
            avg_p = sum((i + 1) * acc["place"][i] for i in range(8)) / ptot
            win1 = acc["place"][0] / ptot
            top4 = sum(acc["place"][:4]) / ptot
            power = round(max(0.0, min(100.0, 50.0 + (4.5 - avg_p) * 18.0 + (win1 - 0.125) * 35.0)), 1)
            cinfo = chars_meta.get(cid_s) or {}
            sect_id = int(cinfo.get("sect") or (int(cid_s[0]) if cid_s else 0))
            best_combos = sorted(acc["combos"], key=lambda x: (x["avg_place"], -x["win1_rate"]))
            crows.append({
                "char_id": int(cid_s),
                "char_name": cinfo.get("zh") or cid_s,
                "sect_id": sect_id,
                "sect_name": (sects_meta.get(str(sect_id)) or {}).get("zh") or f"门派{sect_id}",
                "g": round(acc["g"], 1),
                "graw": acc["graw"],
                "avg_place": round(avg_p, 2),
                "win1_rate": round(win1 * 100.0, 1),
                "top4_rate": round(top4 * 100.0, 1),
                "power": power,
                "best_careers": [
                    {
                        "key": c["key"],
                        "career_id": c["career_id"],
                        "career_name": c["career_name"],
                        "avg_place": c["avg_place"],
                        "win1_rate": c["win1_rate"],
                        "top4_rate": c["top4_rate"],
                        "graw": c["graw"],
                    }
                    for c in best_combos[:3]
                ],
            })
        crows.sort(key=lambda r: (r["avg_place"], -r["win1_rate"], -r["g"]))
        for idx, r in enumerate(crows, 1):
            r["rank"] = idx
        char_rankings[band_name] = crows

    return {"chars": char_rankings, "combos": combo_rankings}


def iter_shard_jsons(arc_path: Path, tmp_dir: Path):
    """Yield parsed JSON dicts from a `.tar.zst` replay shard using zstandard or system tar."""
    if zstandard is not None:
        raw = arc_path.read_bytes()
        dctx = zstandard.ZstdDecompressor()
        with dctx.stream_reader(io.BytesIO(raw)) as reader:
            data = reader.read()
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
            for mem in tf.getmembers():
                if not mem.isfile() or not mem.name.endswith(".json"):
                    continue
                f = tf.extractfile(mem)
                if f is None:
                    continue
                try:
                    yield json.loads(f.read().decode("utf-8"))
                except Exception:
                    continue
        return

    # Windows fallback: native bsdtar supports zstd directly!
    ex = tmp_dir / arc_path.stem
    ex.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(["tar", "-xf", str(arc_path), "-C", str(ex)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for jf in ex.rglob("*.json"):
            try:
                yield json.loads(jf.read_bytes().decode("utf-8"))
            except Exception:
                continue
    finally:
        shutil.rmtree(ex, ignore_errors=True)


def list_latest_shards(count: int) -> list[tuple[int, str]]:
    """Return latest [(shard_id, repo_rel_path)] supporting both flat and archives/XX/ layouts."""
    shards: dict[int, str] = {}
    # 1. Newer HuggingFace tree layout: archives/<prefix>/<sid>.tar.zst
    try:
        dirs = fetch_json(f"{HF_API}/tree/main/archives", timeout=30)
        dir_paths = sorted(
            (d.get("path") for d in dirs if isinstance(d, dict) and d.get("type") == "directory" and d.get("path")),
            reverse=True,
        )
        for dpath in dir_paths[:3]:
            entries = fetch_json(f"{HF_API}/tree/main/{dpath}", timeout=30)
            for item in entries:
                rel = (item.get("path") or "") if isinstance(item, dict) else ""
                if not rel.endswith(".tar.zst"):
                    continue
                stem = os.path.basename(rel)[:-8]
                if stem.isdigit():
                    shards[int(stem)] = rel
            if len(shards) >= count:
                break
    except Exception as exc:
        print(f"  [warn] tree/archives probe fallback: {exc}", flush=True)

    # 2. Legacy flat root fallback
    if len(shards) < count:
        info = fetch_json(HF_API, timeout=30)
        for sib in info.get("siblings") or ():
            fn = sib.get("rfilename") or ""
            if fn.endswith(".tar.zst"):
                stem = os.path.basename(fn)[:-8]
                if stem.isdigit():
                    shards.setdefault(int(stem), fn)

    ordered = sorted(shards.items(), key=lambda kv: kv[0], reverse=True)
    return ordered[:count]


def extract_fixed_boards(
    shard_entries: list[tuple[int, str] | int],
    id_to_name: dict[int, str],
    *,
    cache_dir: Path | None = None,
    max_boards_per_combo: int = 8,
) -> tuple[dict, dict]:
    """Scan recent S10 replay shards preserving exact 8-slot layout (INCLUDING `0` = 普通攻击)
    and collecting top real `gma...` replay codes for each board layout."""
    # key = (char_id, career_id) -> board_key(tuple of base_ids incl. 0) -> stats
    # stats = {
    #   "4000": [games, wins], "6000": [games, wins], "3000": [games, wins],
    #   "slot_lv_sum": [0]*8, "slot_lv_cnt": [0]*8,
    #   "samples": list of (priority_tuple, replay_dict)
    # }
    acc: dict[str, dict[tuple[int, ...], dict]] = defaultdict(dict)
    total_games_scanned = 0
    total_r5_rounds = 0
    latest_version = ""
    shards_done = []

    work_dir = Path(tempfile.mkdtemp(prefix="yxp_fixed_boards_"))
    try:
        for entry_item in shard_entries:
            if isinstance(entry_item, tuple):
                sid, rel_path = entry_item
            else:
                sid, rel_path = int(entry_item), f"{int(entry_item)}.tar.zst"
            arc = (cache_dir / f"{sid}.tar.zst") if cache_dir else (work_dir / f"{sid}.tar.zst")
            if cache_dir:
                cache_dir.mkdir(parents=True, exist_ok=True)
            if not arc.exists():
                try:
                    arc.write_bytes(fetch_bytes(f"{HF_RESOLVE}/{rel_path}", timeout=45))
                except Exception as exc:
                    print(f"  [warn] skip shard {sid} ({rel_path}): {exc}", flush=True)
                    continue

            shard_r5 = 0
            for obj in iter_shard_jsons(arc, work_dir):
                d = obj.get("data") if isinstance(obj, dict) else None
                if not isinstance(d, dict):
                    continue
                if d.get("gameMode") != 3 or d.get("seasonMec") != 10:
                    continue
                char_id = d.get("charId")
                career_id = d.get("career")
                if not isinstance(char_id, int) or not isinstance(career_id, int) or career_id <= 0:
                    continue
                rscore = int(d.get("beginRankScore") or 0)
                daoxin = int(d.get("beginDaoXinRankScore") or 0)
                eff_score = max(rscore, daoxin)
                if eff_score < 3000:
                    continue

                total_games_scanned += 1
                ver = str(d.get("version") or "")
                if ver > latest_version:
                    latest_version = ver
                uid = d.get("uid")
                code_id = d.get("codeId")
                rank = d.get("battleRank")
                total_rounds = int(d.get("round") or 0)
                combo_key = f"{char_id}_{career_id}"
                combo_map = acc[combo_key]

                for rs in d.get("roundStats") or ():
                    rnd = int(rs.get("round") or 0)
                    for side_k in ("p1", "p2"):
                        side = rs.get(side_k)
                        if not isinstance(side, dict):
                            continue
                        pub = side.get("publicData") or {}
                        if pub.get("uid") != uid or pub.get("level") != 5:
                            continue
                        priv = side.get("privateData") or {}
                        raw_used = priv.get("usedCards") or []
                        unlock = int(priv.get("unlockGrids") or len(raw_used) or 8)
                        slot_n = min(8, max(len(raw_used), unlock))
                        if slot_n <= 0:
                            continue
                        # PRESERVE EXACT 8-SLOT LAYOUT INCLUDING `0` (empty normal-attack slot)!
                        raw_slots = [int(raw_used[i]) if (i < len(raw_used) and isinstance(raw_used[i], int) and raw_used[i] > 0) else 0 for i in range(slot_n)]
                        if not any(raw_slots):
                            continue
                        # Trim ONLY trailing 0s beyond unlock? Keep full `unlock` (8 in R5) so [..., 0, 0, ...] and trailing empty slots are 100% faithful!
                        bkey = tuple(base_card_id(c) for c in raw_slots)
                        won = (rs.get("winerId") == uid)
                        entry = combo_map.get(bkey)
                        if entry is None:
                            entry = {
                                "3000": [0, 0],
                                "4000": [0, 0],
                                "6000": [0, 0],
                                "lv_sum": [0] * len(bkey),
                                "lv_cnt": [0] * len(bkey),
                                "replays": {},  # code_id -> best replay dict
                            }
                            combo_map[bkey] = entry
                        entry["3000"][0] += 1
                        if won:
                            entry["3000"][1] += 1
                        if eff_score >= 4000:
                            entry["4000"][0] += 1
                            if won:
                                entry["4000"][1] += 1
                        if eff_score >= 6000:
                            entry["6000"][0] += 1
                            if won:
                                entry["6000"][1] += 1
                        for idx, cid in enumerate(raw_slots):
                            if cid > 0:
                                entry["lv_sum"][idx] += card_level(cid)
                                entry["lv_cnt"][idx] += 1
                        if isinstance(code_id, int) and code_id > 0 and isinstance(rank, int) and 0 <= rank <= 7 and total_rounds > 0:
                            # Prefer: winning round, 1st place (rank=0), higher score, later round
                            prio = (1 if rank == 0 else 0, 1 if won else 0, -rank, eff_score, rnd)
                            prev = entry["replays"].get(code_id)
                            if prev is None or prio > prev[0]:
                                entry["replays"][code_id] = (
                                    prio,
                                    {
                                        "code": encrypt_record_code(code_id, total_rounds, rank),
                                        "round_code": encrypt_record_code(code_id, rnd, rank),
                                        "code_id": code_id,
                                        "rank": rank + 1,
                                        "round": rnd,
                                        "total_rounds": total_rounds,
                                        "score": eff_score,
                                        "daoxin": daoxin,
                                        "won_round": won,
                                        "version": ver,
                                    },
                                )
                        shard_r5 += 1
                        total_r5_rounds += 1
                        break
            shards_done.append(sid)
            print(f"  shard {sid}: +{shard_r5} R5 boards (total games={total_games_scanned}, R5={total_r5_rounds})", flush=True)
            if not cache_dir:
                arc.unlink(missing_ok=True)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    # Finalize top fixed 8-slot boards per (char_id, career_id)
    boards_out: dict[str, list[dict]] = {}
    for combo_key, bmap in acc.items():
        rows = []
        for bkey, st in bmap.items():
            g3, w3 = st["3000"]
            g4, w4 = st["4000"]
            g6, w6 = st["6000"]
            # Pick best available display tier with decent sample
            if g6 >= 3:
                tier_tag, dg, dw = "6000+", g6, w6
            elif g4 >= 3:
                tier_tag, dg, dw = "4000+", g4, w4
            else:
                tier_tag, dg, dw = "3000+", g3, w3
            if g3 < 2:
                continue
            wr = round(dw / dg * 100.0, 1) if dg > 0 else 0.0
            has_empty = any(b == 0 for b in bkey)
            slots = []
            for idx, bid in enumerate(bkey):
                if bid == 0:
                    slots.append({"slot": idx + 1, "base_id": 0, "name": "普通攻击", "empty": True, "avg_lv": 0})
                else:
                    avg_lv = round(st["lv_sum"][idx] / st["lv_cnt"][idx]) if st["lv_cnt"][idx] else 1
                    slots.append({
                        "slot": idx + 1,
                        "base_id": bid,
                        "name": id_to_name.get(bid, f"牌#{bid}"),
                        "empty": False,
                        "avg_lv": int(max(1, min(3, avg_lv))),
                    })
            top_replays = [
                item[1]
                for item in sorted(st["replays"].values(), key=lambda x: x[0], reverse=True)[:2]
            ]
            # Rank boards by weighted quality (6000+ & 4000+ favored, plus winrate & sample size)
            quality = (g6 * 3.0 + g4 * 1.5 + g3 * 0.5) * ((dw + 1.0) / (dg + 2.0)) ** 1.5
            rows.append({
                "tier": tier_tag,
                "games": dg,
                "games_6k": g6,
                "games_4k": g4,
                "games_3k": g3,
                "wr": wr,
                "wr_6k": round(w6 / g6 * 100.0, 1) if g6 > 0 else None,
                "wr_4k": round(w4 / g4 * 100.0, 1) if g4 > 0 else None,
                "has_empty": has_empty,
                "empty_count": sum(1 for b in bkey if b == 0),
                "slots": slots,
                "replays": top_replays,
                "_q": quality,
            })
        rows.sort(key=lambda r: (-r["_q"], -r["games"]))
        clean_rows = [{k: v for k, v in r.items() if k != "_q"} for r in rows[:max_boards_per_combo]]
        if clean_rows:
            boards_out[combo_key] = clean_rows

    meta_scan = {
        "shards_scanned": len(shards_done),
        "latest_shard": max(shards_done) if shards_done else None,
        "oldest_shard": min(shards_done) if shards_done else None,
        "games_scanned": total_games_scanned,
        "r5_boards_scanned": total_r5_rounds,
        "latest_game_version": latest_version,
        "empty_slots_preserved": True,
    }
    return boards_out, meta_scan


def main():
    ap = argparse.ArgumentParser(description="Build fixed S10 Yi Xian meta & 8-slot board snapshot")
    ap.add_argument("--shards", type=int, default=20, help="Number of latest HF replay shards to scan (1 shard = 1000 matches)")
    ap.add_argument("--outdir", type=Path, default=Path(__file__).resolve().parents[1] / "data")
    ap.add_argument("--cache-dir", type=Path, default=None, help="Optional shard cache dir")
    ap.add_argument("--local-catalog", type=Path, default=Path(__file__).resolve().parent / "card_names_s10.json", help="Optional local card catalog JSON for Chinese names")
    args = ap.parse_args()

    print("[1/4] Loading S10 full-season ranking data & card names...", flush=True)
    local_s10 = args.outdir / "season10.json"
    local_builds = args.outdir / "season10_builds.json"
    local_names = args.outdir / "names.json"
    if local_s10.is_file() and local_builds.is_file() and local_names.is_file():
        s10 = json.loads(local_s10.read_text(encoding="utf-8"))
        s10_builds = json.loads(local_builds.read_text(encoding="utf-8"))
        names = json.loads(local_names.read_text(encoding="utf-8"))
        print("      Using local data/season10*.json (authoritative standalone snapshot)", flush=True)
    else:
        s10 = fetch_json(f"{STATS_BASE}/season10.json")
        s10_builds = fetch_json(f"{STATS_BASE}/season10_builds.json")
        names = fetch_json(f"{STATS_BASE}/names.json")
    id_to_name = load_card_names(s10_builds, args.local_catalog)
    print(f"      Loaded {len(id_to_name)} card names, S10 selfRecords={s10.get('meta', {}).get('selfRecords')}", flush=True)

    print("[2/4] Computing 6000+/4000+/3000+ character & combo strength rankings...", flush=True)
    rankings = compute_rankings(s10, names)
    print(
        f"      Chars(6k)={len(rankings['chars']['6000'])}, Combos(6k)={len(rankings['combos']['6000'])}, "
        f"Combos(4k)={len(rankings['combos']['4000'])}",
        flush=True,
    )

    print(f"[3/4] Scanning latest {args.shards} raw replay shards (preserving empty 0 = 普通攻击 slots + gma replay codes)...", flush=True)
    shard_ids = list_latest_shards(args.shards)
    fixed_boards, scan_meta = extract_fixed_boards(shard_ids, id_to_name, cache_dir=args.cache_dir)
    print(f"      Extracted fixed 8-slot boards for {len(fixed_boards)} character+career combos!", flush=True)

    now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "schema": 1,
        "season": 10,
        "season_name": "百家之道",
        "generated_utc": now_utc,
        "upstream_generated_utc": (s10.get("meta") or {}).get("generated"),
        "self_records": (s10.get("meta") or {}).get("selfRecords"),
        "scan": scan_meta,
        "rankings": rankings,
        "fixed_boards": fixed_boards,
    }

    args.outdir.mkdir(parents=True, exist_ok=True)
    out_file = args.outdir / "meta_s10_fixed.json"
    tmp = out_file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, out_file)
    print(f"[4/4] Wrote {out_file} ({out_file.stat().st_size / 1024:.1f} KB)", flush=True)


if __name__ == "__main__":
    main()
