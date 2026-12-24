"""(a) 輸入端 -ss + -c copy 的實際切點、edit list 與 A/V 起點差。

對每個來源、每個要求時間 T、每種指令變體，量測：
- 輸出各串流 start_time／duration
- 播放時（套用 edit list）第一格畫面對應來源哪一格 → 實際起點 actual_start
- 忽略 edit list 時（剪映、部分播放器可能如此）第一格對應來源哪一格
- 輸出時間軸上聲音標記減畫面標記 → A/V 偏移（正值＝聲音較晚）
- shift_v / shift_a：來源時間 = 輸出時間 + shift（字幕重新計時要用的值）

用法：python spikes/a_copy_cut.py
"""
from __future__ import annotations

import bisect

from common import (MEDIA, OUT, audio_marks, ff, frame_hashes, keyframes, pair_offsets, save, stats,
                    stream_times, video_first_last, video_marks)

WORK = OUT / "a"
WORK.mkdir(exist_ok=True)
DUR = "20"


def variants(T: float, kf: float, pcm: bool) -> dict[str, list[str]]:
    ac = ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k"] if pcm else ["-c", "copy"]
    base = ["-map", "0:v:0", "-map", "0:a:0", *ac, "-map_metadata", "-1"]
    return {
        "ss_T": ["-ss", f"{T}", "-i", "{src}", "-t", DUR, *base],
        "ss_T_make_zero": ["-ss", f"{T}", "-i", "{src}", "-t", DUR, *base, "-avoid_negative_ts", "make_zero"],
        "ss_T_make_zero_noedl": ["-ss", f"{T}", "-i", "{src}", "-t", DUR, *base, "-avoid_negative_ts", "make_zero",
                                 "-use_editlist", "0"],
        "ss_kf_make_zero": ["-ss", f"{kf:.6f}", "-i", "{src}", "-t", DUR, *base, "-avoid_negative_ts", "make_zero"],
        "ss_kf+1ms_make_zero": ["-ss", f"{kf + 0.001:.6f}", "-i", "{src}", "-t", DUR, *base,
                                "-avoid_negative_ts", "make_zero"],
        "ss_kf+1ms_make_zero_noedl": ["-ss", f"{kf + 0.001:.6f}", "-i", "{src}", "-t", DUR, *base,
                                      "-avoid_negative_ts", "make_zero", "-use_editlist", "0"],
    }


def first_src_time(out, src_map: dict[str, float], *pre: str) -> tuple[float | None, int]:
    rows = frame_hashes(out, *pre)
    return (src_map.get(rows[0][1]) if rows else None), len(rows)


def main() -> None:
    cases = {
        "src_gop8.mp4": [13.5, 16.0, 17.9, 40.25],
        "src_gop1.mp4": [13.5, 16.016, 17.9, 40.25],
        "src_pcm.mov": [13.5, 16.016, 40.25],
    }
    results = []
    for name, times in cases.items():
        src = MEDIA / name
        kfs = keyframes(src)
        src_map = {h: t for t, h in frame_hashes(src)}
        assert len(src_map) > 8000, "來源影格應該都不同"
        for T in times:
            kf = kfs[bisect.bisect_right(kfs, T + 1e-9) - 1]
            for vname, args in variants(T, kf, name.endswith(".mov")).items():
                out = WORK / f"{src.stem}_{T}_{vname}.mp4"
                ff(*[a.replace("{src}", str(src)) for a in args], str(out))
                st = stream_times(out)
                first_src, nframes = first_src_time(out, src_map)
                first_src_noedl, nframes_noedl = first_src_time(out, src_map, "-ignore_editlist", "1")
                v0, _, _ = video_first_last(out)
                off = pair_offsets(audio_marks(out), video_marks(out))
                off_noedl = pair_offsets(audio_marks(out, noedl=True), video_marks(out, noedl=True))
                shift_v = None if first_src is None else round(first_src - v0, 4)
                med = sorted(off)[len(off) // 2] if off else None
                r = {
                    "src": name, "T": T, "kf_le_T": kf, "variant": vname,
                    **{k: round(v, 4) for k, v in st.items()},
                    "play_first_frame_src": first_src, "play_frames": nframes,
                    "noedl_first_frame_src": first_src_noedl, "noedl_frames": nframes_noedl,
                    "play_first_pts": v0,
                    "av_offset": stats(off),
                    "av_offset_noedl": stats(off_noedl),
                    "shift_v": shift_v,
                    "shift_a": None if (shift_v is None or med is None) else round(shift_v - med, 4),
                }
                results.append(r)
                print(f"{name:13} T={T:<7} kf={kf:<7} {vname:22} play_src={first_src} noedl_src={first_src_noedl} "
                      f"v_start={st.get('v_start')} a_start={st.get('a_start')} dur={st['format_duration']:.3f} "
                      f"av={r['av_offset'].get('median_ms')}ms av_noedl={r['av_offset_noedl'].get('median_ms')}ms shift_v={shift_v} shift_a={r['shift_a']}")
    save("a_copy_cut", results)


if __name__ == "__main__":
    main()
