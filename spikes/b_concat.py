"""(b) concat：逐段切檔再串接 vs. 在原檔用 inpoint/outpoint；以及重新編碼路徑。

10 個 piece，量測：
- 輸出總長 vs. 預期（copy：Σ(b-kf)；重新編碼：Σ(b-a)）
- 全片每個標記的 A/V 偏移（看有沒有累積漂移）
- 用 framemd5 把輸出的每一格對回來源 → 每段實際的來源起訖、影格數、輸出起點，
  和「依實測值推算的重新計時」比較誤差
- 解碼錯誤／時間戳警告數

用法：python spikes/b_concat.py [src_gop8.mp4 src_gop1.mp4 src_pcm.mov]
"""
from __future__ import annotations

import bisect
import sys
import time

from common import (FFMPEG, MEDIA, OUT, audio_marks, ff, frame_hashes, keyframes, pair_offsets, run, save,
                    stats, stream_times, video_marks)

WORK = OUT / "b"
WORK.mkdir(exist_ok=True)

A = [5.3, 33.7, 61.2, 90.05, 118.6, 146.9, 175.4, 203.3, 231.75, 260.2]
L = [14.2, 12.5, 16.1, 13.3, 15.7, 12.9, 14.6, 13.1, 15.2, 16.4]
PIECES = [(a, round(a + n, 3)) for a, n in zip(A, L)]
# 正式建議是 -preset veryfast -crf 20；這裡量測用無損 -qp 0，解碼後的影格和來源逐位元相同，
# 才能用 framemd5 對回來源（時間戳行為與 crf 模式相同）。
X264 = ["-c:v", "libx264", "-preset", "ultrafast", "-qp", "0", "-pix_fmt", "yuv420p"]
AAC = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]


def concat_list(path, entries: list[str]) -> None:
    path.write_text("ffconcat version 1.0\n" + "\n".join(entries) + "\n")


def concat(lst, out, extra=()) -> str:
    p = run([FFMPEG, "-nostdin", "-hide_banner", "-y", "-loglevel", "warning", "-f", "concat", "-safe", "0",
             "-i", str(lst), "-map", "0:v", "-map", "0:a", "-c", "copy", *extra, str(out)])
    return p.stderr


def decode_errors(path) -> int:
    p = run([FFMPEG, "-nostdin", "-hide_banner", "-v", "error", "-i", str(path), "-f", "null", "-"], check=False)
    return len([x for x in p.stderr.splitlines() if x.strip()])


def segments(out, src_map) -> list[dict]:
    """把輸出影格依 (src - out) 的位移分組：位移跳超過 0.5 秒才算新的 piece。

    同一 piece 內位移和起點差超過 10ms 的影格記為 glitch（片尾 B-frame 掉格、時間戳被擠）。
    """
    rows = frame_hashes(out)
    segs, cur = [], None
    missing = 0
    for t_out, h in rows:
        t_src = src_map.get(h)
        if t_src is None:
            missing += 1
            continue
        shift = t_src - t_out
        if cur is None or abs(shift - cur["shift"]) > 0.5:
            cur = {"out_start": t_out, "src_start": t_src, "shift": shift, "frames": 0, "glitch": 0,
                   "src_seen": set()}
            segs.append(cur)
        cur["frames"] += 1
        cur["glitch"] += abs(shift - cur["shift"]) > 0.010
        cur["src_seen"].add(round(t_src, 4))
        cur["src_end"] = max(cur.get("src_end", t_src), t_src)
    for s in segs:
        s["dup_frames"] = s["frames"] - len(s.pop("src_seen"))
        for k in ("out_start", "src_start", "src_end", "shift"):
            s[k] = round(s[k], 4)
    if missing:
        segs.append({"unmatched_frames": missing})
    return segs


def per_piece_shift(marks_out, segs, src_marks, idx) -> float | None:
    """piece idx 內，輸出標記 t_o 對應的來源標記 t_s，回傳 median(t_o - t_s)。"""
    lo = segs[idx]["out_start"] - 0.2
    hi = segs[idx + 1]["out_start"] - 0.2 if idx + 1 < len(segs) else 1e9
    approx = segs[idx]["shift"]
    vals = []
    for t_o in marks_out:
        if not lo <= t_o < hi:
            continue
        guess = t_o + approx
        t_s = min(src_marks, key=lambda x: abs(x - guess))
        if abs(t_s - guess) < 0.15:
            vals.append(t_o - t_s)
    return sorted(vals)[len(vals) // 2] if vals else None


def measure(name, out, expected_dur, predicted_starts, src_map, src_marks, warnings="", sum_pieces=None,
            secs=None) -> dict:
    """predicted_starts[i] = (src0, out0)：預測來源時間 src0 出現在輸出時間 out0。"""
    st = stream_times(out)
    v, a = video_marks(out), audio_marks(out)
    off = pair_offsets(a, v)
    vn, an = video_marks(out, noedl=True), audio_marks(out, noedl=True)
    segs = segments(out, src_map)
    real = [s for s in segs if "out_start" in s]
    err_v, err_a = [], []
    for i, (src0, pred) in enumerate(predicted_starts[:len(real)]):
        sv, sa = per_piece_shift(v, real, src_marks, i), per_piece_shift(a, real, src_marks, i)
        err_v.append(None if sv is None else round((sv - (pred - src0)) * 1000, 1))
        err_a.append(None if sa is None else round((sa - (pred - src0)) * 1000, 1))
    r = {
        "case": name, "expected_dur": round(expected_dur, 3), **{k: round(x, 4) for k, x in st.items()},
        "dur_err_ms": round((st["format_duration"] - expected_dur) * 1000, 1),
        "dur_vs_sum_pieces_ms": None if sum_pieces is None else round((st["format_duration"] - sum_pieces) * 1000, 1),
        "elapsed_s": None if secs is None else round(secs, 2),
        "av_offset": stats(off), "av_offset_noedl": stats(pair_offsets(an, vn)),
        "av_offset_first_last_ms": [round(off[0] * 1000, 1), round(off[-1] * 1000, 1)] if off else None,
        "segments": len(real),
        "pieces_src": [(s["src_start"], s["src_end"], s["frames"], s["dup_frames"]) for s in real],
        "dup_frames": sum(s["dup_frames"] for s in real),
        "retime_err_video_ms": err_v, "retime_err_audio_ms": err_a,
        "unmatched_frames": sum(s.get("unmatched_frames", 0) for s in segs),
        "decode_errors": decode_errors(out),
        "mux_warnings": len([x for x in warnings.splitlines() if x.strip()]),
        "mux_warning_sample": warnings.splitlines()[:3],
    }
    print(f"{name:42} dur={st['format_duration']:.3f} exp={expected_dur:.3f} err={r['dur_err_ms']}ms "
          f"vs_sum={r['dur_vs_sum_pieces_ms']} t={r['elapsed_s']}s segs={len(real)} dup={r['dup_frames']} "
          f"dec_err={r['decode_errors']} warn={r['mux_warnings']}\n"
          f"    av={r['av_offset']} av_noedl_med={r['av_offset_noedl'].get('median_ms')}\n"
          f"    retime_err_v={err_v}\n    retime_err_a={err_a}")
    return r


def run_source(name: str) -> list[dict]:
    src = MEDIA / name
    pcm = name.endswith(".mov")
    kfs = keyframes(src)
    src_map = {h: t for t, h in frame_hashes(src)}
    src_marks = video_marks(src)
    kf_of = [kfs[bisect.bisect_right(kfs, a + 1e-9) - 1] for a, _ in PIECES]
    copy_a = ["-c:v", "copy", *AAC] if pcm else ["-c", "copy"]
    exp_copy = sum(b - kf for (a, b), kf in zip(PIECES, kf_of))
    exp_enc = sum(b - a for a, b in PIECES)
    res = []
    stem = src.stem

    def cut_pieces(tag, ss_of, opts):
        """逐段切檔；回傳 (清單檔, 預測起點, Σpiece 實測長度, 秒數)。"""
        files, pred, o, t0 = [], [], 0.0, time.monotonic()
        for i, ((a, b), s0) in enumerate(zip(PIECES, ss_of)):
            p = WORK / f"{stem}_{tag}_{i:02d}.mp4"
            ss = s0 + 0.001 if tag.startswith("c1") else s0
            ff("-ss", f"{ss:.6f}", "-i", str(src), "-t", f"{b - s0:.6f}", "-map", "0:v:0", "-map", "0:a:0",
               *opts, "-map_metadata", "-1", str(p))
            st = stream_times(p)
            # 依實測值推算：來源 s0 出現在 piece 內的 v_start，piece 在輸出中從 o 開始
            pred.append((s0, o + st["v_start"]))
            o += st["format_duration"]
            files.append(f"file '{p}'")
        lst = WORK / f"{stem}_{tag}.txt"
        concat_list(lst, files)
        return lst, pred, o, time.monotonic() - t0

    # --- copy 方法 1：逐段切檔再串接（piece／最終輸出 有或沒有 edit list）
    for edl in ("edl", "noedl"):
        noedl = ["-use_editlist", "0"] if edl == "noedl" else []
        lst, pred, total, secs = cut_pieces(f"c1{edl}", kf_of, [*copy_a, "-avoid_negative_ts", "make_zero", *noedl])
        for final in ("edl", "noedl"):
            out = WORK / f"{stem}_c1{edl}_final{final}.mp4"
            t0 = time.monotonic()
            w = concat(lst, out, ["-use_editlist", "0"] if final == "noedl" else [])
            res.append(measure(f"{stem} copy files piece={edl} out={final}", out, exp_copy, pred, src_map, src_marks, w,
                               total, secs + time.monotonic() - t0))

    # --- copy 方法 2：直接 inpoint/outpoint（pcm 來源不能 -c copy 進 mp4，跳過）
    if not pcm:
        entries, pred, o = [], [], 0.0
        for (a, b), kf in zip(PIECES, kf_of):
            entries += [f"file '{src}'", f"inpoint {kf:.6f}", f"outpoint {b:.6f}"]
            pred.append((kf, o))
            o += b - kf
        lst = WORK / f"{stem}_c2.txt"
        concat_list(lst, entries)
        for extra_name, extra in (("plain", []), ("make_zero", ["-avoid_negative_ts", "make_zero"])):
            out = WORK / f"{stem}_c2_{extra_name}.mp4"
            t0 = time.monotonic()
            w = concat(lst, out, extra)
            res.append(measure(f"{stem} copy inpoint/outpoint {extra_name}", out, exp_copy, pred, src_map, src_marks, w,
                               None, time.monotonic() - t0))

    # --- 重新編碼 R1：逐段重新編碼再 copy 串接
    for edl in ("edl", "noedl"):
        noedl = ["-use_editlist", "0"] if edl == "noedl" else []
        lst, pred, total, secs = cut_pieces(f"r1{edl}", [a for a, _ in PIECES], [*X264, *AAC, *noedl])
        out = WORK / f"{stem}_r1{edl}_final.mp4"
        t0 = time.monotonic()
        w = concat(lst, out, noedl)
        res.append(measure(f"{stem} reencode files piece={edl}", out, exp_enc, pred, src_map, src_marks, w, total,
                           secs + time.monotonic() - t0))

    # --- 重新編碼 R2：單一輸入，trim/atrim + concat filter（會從頭解碼整支來源）
    # --- 重新編碼 R3：每段一個 -ss/-t 輸入（輸入端精準 seek）+ concat filter
    pred, o = [], 0.0
    for a, b in PIECES:
        pred.append((a, o))
        o += b - a
    parts, labels = [], []
    for i, (a, b) in enumerate(PIECES):
        parts.append(f"[0:v]trim=start={a}:end={b},setpts=PTS-STARTPTS[v{i}];"
                     f"[0:a]atrim=start={a}:end={b},asetpts=PTS-STARTPTS[a{i}]")
        labels.append(f"[v{i}][a{i}]")
    fc = ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(PIECES)}:v=1:a=1[v][a]"
    out = WORK / f"{stem}_r2.mp4"
    t0 = time.monotonic()
    ff("-i", str(src), "-filter_complex", fc, "-map", "[v]", "-map", "[a]", *X264, *AAC, str(out))
    res.append(measure(f"{stem} reencode trim+concat filter", out, exp_enc, pred, src_map, src_marks, "", None,
                       time.monotonic() - t0))

    inputs, labels = [], []
    for i, (a, b) in enumerate(PIECES):
        inputs += ["-ss", f"{a:.6f}", "-t", f"{b - a:.6f}", "-i", str(src)]
        labels.append(f"[{i}:v:0][{i}:a:0]")
    fc = "".join(labels) + f"concat=n={len(PIECES)}:v=1:a=1[v][a]"
    out = WORK / f"{stem}_r3.mp4"
    t0 = time.monotonic()
    ff(*inputs, "-filter_complex", fc, "-map", "[v]", "-map", "[a]", *X264, *AAC, str(out))
    res.append(measure(f"{stem} reencode multi-input+concat filter", out, exp_enc, pred, src_map, src_marks, "", None,
                       time.monotonic() - t0))
    return res


def main() -> None:
    names = sys.argv[1:] or ["src_gop8.mp4", "src_gop1.mp4", "src_pcm.mov"]
    allres = []
    for n in names:
        allres += run_source(n)
    save("b_concat", allres)


if __name__ == "__main__":
    main()
