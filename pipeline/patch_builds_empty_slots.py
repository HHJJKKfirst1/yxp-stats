#!/usr/bin/env python3
"""Patch season10_builds.json in-place using real 8-slot boards from meta_s10_fixed.json:
1. Adds virtual card family `普通攻击` (img=0) to `families`.
2. Restores exact `0` (empty normal-attack) slots into compacted <8-slot R5 boards & variations.
3. Attaches `board_replays` mapping (combo_key + board family sequence -> real `gma...` replay codes).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def base_id(cid: int) -> int:
    if not isinstance(cid, int) or cid <= 0:
        return 0
    return cid - ((cid // 10000) % 100) * 10000


def main():
    root = Path(__file__).resolve().parents[1]
    builds_path = root / "data" / "season10_builds.json"
    fixed_path = root / "data" / "meta_s10_fixed.json"

    bd = json.loads(builds_path.read_text(encoding="utf-8"))
    fx = json.loads(fixed_path.read_text(encoding="utf-8"))

    families = bd["families"]
    empty_idx = next((i for i, f in enumerate(families) if isinstance(f, dict) and f.get("img") == 0), None)
    if empty_idx is None:
        empty_idx = len(families)
        families.append({
            "i": empty_idx,
            "en": "Normal Attack",
            "cn": "普通攻击",
            "img": 0,
            "pop": 0.0,
        })

    # Index observed real 8-slot boards per combo_key ("charId_careerId")
    # seq_index[combo_key][non_empty_base_seq] = best board dict (preferring has_empty & highest games)
    # set_index[combo_key][sorted_non_empty_bases] = best board dict (for replay code lookup / fallback)
    seq_index: dict[str, dict[tuple[int, ...], dict]] = {}
    set_index: dict[str, dict[tuple[int, ...], dict]] = {}

    for combo_key, rows in (fx.get("fixed_boards") or {}).items():
        s_map = seq_index.setdefault(combo_key, {})
        m_map = set_index.setdefault(combo_key, {})
        for b in rows:
            slots = b.get("slots") or []
            ne_seq = tuple(int(sl["base_id"]) for sl in slots if not sl.get("empty") and int(sl.get("base_id") or 0) > 0)
            if not ne_seq:
                continue
            ne_set = tuple(sorted(ne_seq))
            score = (1 if b.get("has_empty") else 0, int(b.get("games_6k") or 0), int(b.get("games") or 0), float(b.get("wr") or 0.0))
            prev = s_map.get(ne_seq)
            if prev is None or score > prev["_sc"]:
                s_map[ne_seq] = dict(b, _sc=score)
            prev_m = m_map.get(ne_set)
            if prev_m is None or score > prev_m["_sc"]:
                m_map[ne_set] = dict(b, _sc=score)

    def resolve_non_empty_bases(f_seq, img_seq):
        out = []
        for idx, fi in enumerate(f_seq):
            if fi == empty_idx:
                continue
            cid = img_seq[idx] if (isinstance(img_seq, list) and idx < len(img_seq)) else 0
            if not cid and isinstance(fi, int) and 0 <= fi < len(families):
                cid = int(families[fi].get("img") or 0)
            out.append(base_id(int(cid or 0)))
        return tuple(out)

    def expand_pair(combo_key: str, f_seq: list, img_seq: list | None):
        if not isinstance(f_seq, list) or not f_seq:
            return f_seq, img_seq, []
        imgs = list(img_seq) if isinstance(img_seq, list) else [int(families[fi].get("img") or 0) for fi in f_seq]
        # Already expanded on a previous run?
        if empty_idx in f_seq:
            ne_seq = resolve_non_empty_bases(f_seq, imgs)
            hit = (seq_index.get(combo_key) or {}).get(ne_seq) or (set_index.get(combo_key) or {}).get(tuple(sorted(ne_seq)))
            return f_seq, imgs, (hit.get("replays") or []) if hit else []

        ne_seq = resolve_non_empty_bases(f_seq, imgs)
        hit = (seq_index.get(combo_key) or {}).get(ne_seq)
        replays = (hit.get("replays") or []) if hit else []
        if not replays:
            hit_set = (set_index.get(combo_key) or {}).get(tuple(sorted(ne_seq)))
            if hit_set:
                replays = hit_set.get("replays") or []

        if len(f_seq) < 8 and hit and hit.get("has_empty"):
            obs_slots = hit.get("slots") or []
            non_empty_obs = [sl for sl in obs_slots if not sl.get("empty")]
            if len(non_empty_obs) == len(f_seq):
                new_f = []
                new_img = []
                ptr = 0
                for sl in obs_slots:
                    if sl.get("empty"):
                        new_f.append(empty_idx)
                        new_img.append(0)
                    else:
                        new_f.append(f_seq[ptr])
                        new_img.append(imgs[ptr] if ptr < len(imgs) else int(families[f_seq[ptr]].get("img") or 0))
                        ptr += 1
                if ptr == len(f_seq):
                    return new_f, new_img, replays
        return f_seq, imgs, replays

    patched_rows = 0
    patched_vars = 0
    board_replays: dict[str, list[dict]] = {}

    def record_replays(combo_key: str, f_seq: list, replays: list):
        if not replays:
            return
        k = f"{combo_key}|{','.join(map(str, f_seq))}"
        if k not in board_replays:
            board_replays[k] = [
                {
                    "code": r["code"],
                    "rank": r.get("rank", 1),
                    "score": r.get("score", 0),
                    "round": r.get("round", 0),
                }
                for r in replays[:2]
            ]

    builds = bd.get("builds") or {}
    for bkey, bval in builds.items():
        if not isinstance(bval, dict):
            continue
        combo_key = bkey.split("|", 1)[0]
        if combo_key not in seq_index and combo_key not in set_index:
            continue

        for sec in ("boards", "mboards"):
            sec_map = bval.get(sec)
            if not isinstance(sec_map, dict):
                continue
            for rk, rows in sec_map.items():
                # In boards, only patch R5 (化神期, 8 grids unlocked); in mboards (all late-game R12+), patch all
                if sec == "boards" and str(rk) != "5":
                    continue
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, list) or len(row) < 3:
                        continue
                    orig_f = row[0]
                    orig_imgs = row[3] if len(row) > 3 else None
                    new_f, new_imgs, reps = expand_pair(combo_key, orig_f, orig_imgs)
                    if new_f != orig_f:
                        row[0] = new_f
                        if len(row) > 3:
                            row[3] = new_imgs
                        else:
                            row.append(new_imgs)
                        patched_rows += 1
                    record_replays(combo_key, row[0], reps)

                    vars_list = row[2] if isinstance(row[2], list) else []
                    for var in vars_list:
                        if not isinstance(var, list) or len(var) < 2:
                            continue
                        vf = var[0]
                        vimgs = var[2] if len(var) > 2 else None
                        new_vf, new_vimgs, vreps = expand_pair(combo_key, vf, vimgs)
                        if new_vf != vf:
                            var[0] = new_vf
                            if len(var) > 2:
                                var[2] = new_vimgs
                            else:
                                var.append(new_vimgs)
                            patched_vars += 1
                        record_replays(combo_key, var[0], vreps)

    bd["empty_fam_idx"] = empty_idx
    bd["board_replays"] = board_replays

    tmp = builds_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(bd, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, builds_path)
    print(f"Patched season10_builds.json! empty_fam_idx={empty_idx}, patched_rows={patched_rows}, patched_vars={patched_vars}, board_replays={len(board_replays)}")

    # Verify Tan Shuyan 2000001_5 R5 #1 & #2!
    tsy = bd["builds"]["2000001_5"]["boards"]["5"]
    for idx in range(min(3, len(tsy))):
        r = tsy[idx]
        nms = [families[fi]["cn"] for fi in r[0]]
        rk = f"2000001_5|{','.join(map(str, r[0]))}"
        print(f"  2000001_5 R5 #{idx+1} (6k raw={r[1][2][0]}): {' → '.join(nms)} | replays={board_replays.get(rk)}")


if __name__ == "__main__":
    main()
