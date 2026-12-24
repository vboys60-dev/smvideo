#!/usr/bin/env python3
"""產生和大綱一致的合成逐字稿 SRT（仿剪映匯出），並對照 expected/transcript.json 自我檢查。"""
from __future__ import annotations

import argparse
import hashlib
import re
from pathlib import Path

import scenario as sc
from common import DEFAULT_CACHE_DIR, check, load_expected

FILENAME = "transcript.srt"


def parse_srt(path: Path) -> list[tuple[int, int, int, str]]:
    """只給自我檢查用的最小讀取器：[(序號, 起, 訖, 文字)]。"""
    def ms(h, m, s, f):
        return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(f)

    t = r"(\d\d):(\d\d):(\d\d),(\d{3})"
    pattern = re.compile(rf"(\d+)\n{t} --> {t}\n(.+)\n\n")
    text = path.read_text(encoding="utf-8")
    cues = [(int(m[1]), ms(*m.group(2, 3, 4, 5)), ms(*m.group(6, 7, 8, 9)), m[10])
            for m in pattern.finditer(text)]
    check(len(cues) == text.count("-->"), "SRT 有格式錯誤的區塊")
    return cues


def verify(path: Path, exp: dict, outline: dict, media: dict) -> None:
    check(hashlib.sha1(path.read_bytes()).hexdigest() == exp["srt_sha1"], "SRT 內容和標準答案不同")
    cues = parse_srt(path)
    check(len(cues) == exp["cue_count"], "字幕句數不對")
    prev_end = 0
    for n, (idx, start, end, text) in enumerate(cues, 1):
        check(idx == n and prev_end <= start < end <= media["duration_ms"], f"第 {n} 句時間不合理")
        check(end - start >= 800, f"第 {n} 句太短")
        prev_end = end
    by_index = {c[0]: c for c in cues}

    # 口誤與重複：設計的要成立，沒設計的不可以出現
    restarts = {(d["remove"]["srt_index"], d["keep"]["srt_index"])
                for d in exp["disfluencies"] if d["kind"] == "restart"}
    repeats = {tuple(c["srt_index"] for c in d["either_of"])
               for d in exp["disfluencies"] if d["kind"] == "repeat"}
    check(len(restarts) >= 2 and len(repeats) >= 2, "口誤／重複案例不足")
    for a, b in restarts:
        check(by_index[b][3].startswith(by_index[a][3]) and by_index[b][1] - by_index[a][2] < 3000,
              f"口誤案例 {a},{b} 不成立")
    for a, b in repeats:
        check(by_index[a][3] == by_index[b][3] and by_index[b][1] - by_index[a][2] < 15000,
              f"重複案例 {a},{b} 不成立")
    for first, second in zip(cues, cues[1:]):
        if second[1] - first[2] < 3000 and sc.too_similar(first[3], second[3], 0.5):
            check((first[0], second[0]) in restarts, f"非預期的相似鄰句：{first[0]},{second[0]}")
    seen: dict = {}
    for idx, _, _, text in cues:
        if text in seen:
            check((seen[text], idx) in repeats, f"非預期的重複句：{seen[text]},{idx}")
        seen[text] = idx

    offtopic = {c["srt_index"] for c in exp["offtopic"]}
    hits = {c[0] for c in cues if any(k in c[3] for k in sc.OFFTOPIC_KEYWORDS)}
    check(hits == offtopic, f"離題關鍵字命中和設計不符：{sorted(hits ^ offtopic)}")
    for word in ("開燈", "麥克風"):
        check(any(word in by_index[i][3] for i in offtopic), f"缺少離題案例 {word}")

    typos = {c["srt_index"] for c in exp["typos"]}
    check(typos and {c[0] for c in cues if "法符" in c[3]} == typos, "錯字案例位置不對")

    def inside(rng):
        return [c for c in cues if rng["start_ms"] <= (c[1] + c[2]) // 2 < rng["end_ms"]]

    units = outline["units"]
    mismatch = exp["mismatch"][0]
    better = mismatch["better_span"]
    for c in cues:
        if any(term in c[3] for term in mismatch["outline_topic_terms"]):
            check(better["start_ms"] <= c[1] and c[2] <= better["end_ms"],
                  f"擲杯相關詞只能出現在指定區段：第 {c[0]} 句")
    check(sum(any(t in c[3] for t in mismatch["outline_topic_terms"]) for c in inside(better)) >= 6,
          "更佳匹配位置的擲杯內容太少")
    check(mismatch["range"]["end_ms"] - mismatch["range"]["start_ms"] > 30_000, "錯置段落要超過 30 秒")

    skip = {(mismatch["unit_no"], mismatch["item_no"])} | {
        (u["unit_no"], u["item_no"]) for u in exp["unknown_items"]}
    for unit_no, unit in enumerate(sc.UNITS, 1):
        for item_no, item in enumerate(unit.items, 1):
            if (unit_no, item_no) in skip:
                continue
            out_item = units[unit_no - 1]["items"][item_no - 1]
            source = "".join([units[unit_no - 1]["title"], units[unit_no - 1]["core"],
                              out_item["title"], out_item["desc"]])
            missing = [t for t in item.terms if t not in source]
            check(not missing, f"第 {unit_no} 單元第 {item_no} 項的關鍵詞不在大綱：{missing}")
            spoken = [c for r in out_item["ranges"] for c in inside(r)]
            with_term = sum(any(t in c[3] for t in item.terms) for c in spoken)
            check(spoken and with_term >= 0.6 * len(spoken),
                  f"第 {unit_no} 單元第 {item_no} 項字幕和大綱對不上（{with_term}/{len(spoken)}）")

    quiet, t = [], 0
    for _, start, end, _ in cues + [(0, media["duration_ms"], media["duration_ms"], "")]:
        if start - t >= media["silence_detect"]["min_dur_ms"]:
            quiet.append({"start_ms": t, "end_ms": start})
        t = end
    check(quiet == media["silences"], "字幕推得的靜音和 media.json 不符")
    check(len(quiet) >= 5, "長靜音案例不足")
    check(bool(exp["overlap_cues"]), "重疊區沒有字幕")


def make(cache_dir: Path, update_expected: bool = False) -> Path:
    cues = sc.build_cues()
    outline = load_expected("outline", sc.expected_outline(), update_expected)
    exp = load_expected("transcript", sc.expected_transcript(cues), update_expected)
    media = load_expected("media", sc.expected_media(cues), update_expected)
    path = cache_dir / FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(sc.render_srt(cues).encode("utf-8"))
    verify(path, exp, outline, media)
    print(f"  {path}（{len(cues)} 句，自我檢查通過）")
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    ap.add_argument("--update-expected", action="store_true")
    args = ap.parse_args()
    make(args.cache_dir, args.update_expected)
