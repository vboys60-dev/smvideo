"""產生 spike 用的測試影片（lavfi），放在 spikes/.out/media/。

- src_gop1.mp4 ：640x360，29.97fps，GOP 30 影格（約 1 秒），B-frame 2，AAC 48k
- src_gop8.mp4 ：640x360，30fps，GOP 240 影格（8 秒），B-frame 3，AAC 48k
- src_pcm.mov  ：同 gop1 的畫面設定，音訊 pcm_s16le（相機／錄音介面常見）

畫面：testsrc2 + 影格編號 + 左上角標記方塊（黑→白）；聲音：與標記同時的 1kHz 音頻。
標記週期 51 影格、持續 9 影格，所以可以同時量 A/V 偏移與實際切點。

用法：python spikes/gen_media.py [--dur 300]
"""
from __future__ import annotations

import argparse

from common import MARK_ON_FRAMES, MARK_PERIOD_FRAMES, MEDIA, ff

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"


def vfilter() -> str:
    return (
        "drawbox=x=10:y=10:w=60:h=60:color=black:t=fill,"
        f"drawbox=x=10:y=10:w=60:h=60:color=white:t=fill:enable='lt(mod(n,{MARK_PERIOD_FRAMES}),{MARK_ON_FRAMES})',"
        f"drawtext=fontfile={FONT}:text='%{{n}}':x=w-200:y=20:fontsize=40:fontcolor=white:box=1:boxcolor=black"
    )


def afilter(fps_num: int, fps_den: int, dur: float) -> str:
    period = f"({MARK_PERIOD_FRAMES}*{fps_den}/{fps_num})"
    on = f"({MARK_ON_FRAMES}*{fps_den}/{fps_num})"
    return f"aevalsrc='if(lt(mod(t,{period}),{on}),0.5*sin(2*PI*1000*t),0)|if(lt(mod(t,{period}),{on}),0.5*sin(2*PI*1000*t),0)':s=48000:d={dur}"


def make(name: str, fps: tuple[int, int], gop: int, bf: int, dur: float, acodec: list[str]) -> None:
    out = MEDIA / name
    if out.exists():
        print("skip", out)
        return
    num, den = fps
    ff("-f", "lavfi", "-i", f"testsrc2=s=640x360:r={num}/{den}:d={dur}",
       "-f", "lavfi", "-i", afilter(num, den, dur),
       "-vf", vfilter(),
       "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
       "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0", "-bf", str(bf),
       *acodec, "-shortest", str(out))
    print("made", out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dur", type=float, default=300)
    a = ap.parse_args()
    aac = ["-c:a", "aac", "-b:a", "128k"]
    make("src_gop1.mp4", (30000, 1001), 30, 2, a.dur, aac)
    make("src_gop8.mp4", (30, 1), 240, 3, a.dur, aac)
    make("src_pcm.mov", (30000, 1001), 30, 2, a.dur, ["-c:a", "pcm_s16le"])


if __name__ == "__main__":
    main()
