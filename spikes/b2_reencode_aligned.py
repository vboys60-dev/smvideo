"""(b) 補充：重新編碼時先把切點對齊到來源影格邊界，再比較 R1／R2。

29.97fps 來源上，未對齊的 [a,b) 會讓每段的畫面長度（整數影格）和聲音長度（b-a）不一樣，
串接後累積誤差。這裡把 a、b 都換成「≥ 該時間的第一個影格時間」，聲音用同一組時間切。

用法：python spikes/b2_reencode_aligned.py [src_gop1.mp4]
"""
from __future__ import annotations

import bisect
import sys
import time

from b_concat import AAC, PIECES, WORK, X264, concat, concat_list, measure
from common import MEDIA, ff, frame_hashes, save, stream_times, video_marks

EPS = 0.0005  # 往前退半毫秒，避免浮點誤差把對齊的那一格排除


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else "src_gop1.mp4"
    src = MEDIA / name
    rows = frame_hashes(src)
    src_map = {h: t for t, h in rows}
    src_marks = video_marks(src)
    times = [t for t, _ in rows]
    al = [(times[bisect.bisect_left(times, a - 1e-6)], times[bisect.bisect_left(times, b - 1e-6)])
          for a, b in PIECES]
    exp = sum(b - a for a, b in al)
    nframes = sum(bisect.bisect_left(times, b - 1e-6) - bisect.bisect_left(times, a - 1e-6) for a, b in al)
    stem = src.stem + "_aligned"
    res = []

    files, pred, o, t0 = [], [], 0.0, time.monotonic()
    for i, (a, b) in enumerate(al):
        p = WORK / f"{stem}_r1_{i:02d}.mp4"
        ff("-ss", f"{a - EPS:.6f}", "-i", str(src), "-t", f"{b - a:.6f}", "-map", "0:v:0", "-map", "0:a:0",
           *X264, *AAC, "-map_metadata", "-1", str(p))
        st = stream_times(p)
        pred.append((a, o + st["v_start"]))
        o += st["format_duration"]
        files.append(f"file '{p}'")
    lst = WORK / f"{stem}_r1.txt"
    concat_list(lst, files)
    out = WORK / f"{stem}_r1_final.mp4"
    w = concat(lst, out)
    res.append(measure(f"{stem} reencode files (aligned)", out, exp, pred, src_map, src_marks, w, o,
                       time.monotonic() - t0))

    parts, labels, pred, o = [], [], [], 0.0
    for i, (a, b) in enumerate(al):
        parts.append(f"[0:v]trim=start={a - EPS:.6f}:end={b - EPS:.6f},setpts=PTS-STARTPTS[v{i}];"
                     f"[0:a]atrim=start={a:.6f}:end={b:.6f},asetpts=PTS-STARTPTS[a{i}]")
        labels.append(f"[v{i}][a{i}]")
        pred.append((a, o))
        o += b - a
    fc = ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(al)}:v=1:a=1[v][a]"
    out = WORK / f"{stem}_r2.mp4"
    t0 = time.monotonic()
    ff("-i", str(src), "-filter_complex", fc, "-map", "[v]", "-map", "[a]", *X264, *AAC, str(out))
    res.append(measure(f"{stem} reencode trim+concat (aligned)", out, exp, pred, src_map, src_marks, "", None,
                       time.monotonic() - t0))
    for r in res:
        r["expected_frames"] = nframes
    print("expected frames", nframes)
    save(f"b2_{src.stem}", res)


if __name__ == "__main__":
    main()
