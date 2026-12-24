"""(f) 單次 pass：silencedetect（stderr）＋ 低解析峰值（stdout PCM）。

產生 2 小時的 lavfi 音訊（AAC m4a，含已知時間的音頻與 >2 秒的長靜音），
用 §3.6 的指令一次解碼，Python 邊讀邊算 100 峰值/秒（int8），量測時間、記憶體與正確性。

用法：python spikes/f_audio_scan.py [--hours 2]
"""
from __future__ import annotations

import argparse
import array
import re
import resource
import subprocess
import sys
import time

from common import FFMPEG, MEDIA, ff, save

SR = 8000
PEAKS_PER_S = 100
HOP = SR // PEAKS_PER_S  # 80 個樣本一個峰值
CHUNK = 64 * 1024

# 每 10 秒一個週期：0–6 秒有聲（像一句話），6–10 秒安靜（4 秒，> d=2）
# 另外每 60 秒的 30–33 秒插入 3 秒的低音量（-40dB）＝應判為靜音
EXPR = ("if(lt(mod(t,10),6),0.3*sin(2*PI*440*t),0)"
        "*if(between(mod(t,60),30,33),0.03,1)")


def make(hours: float) -> "object":
    out = MEDIA / f"audio_{hours:g}h.m4a"
    if not out.exists():
        t0 = time.monotonic()
        ff("-f", "lavfi", "-i", f"aevalsrc='{EXPR}':s=48000:c=stereo:d={hours * 3600}",
           "-c:a", "aac", "-b:a", "128k", str(out))
        print(f"generated {out} in {time.monotonic() - t0:.1f}s")
    return out


def scan(src) -> dict:
    cmd = [FFMPEG, "-nostdin", "-hide_banner", "-i", str(src), "-map", "0:a:0", "-vn",
           "-af", f"silencedetect=noise=-35dB:d=2,aresample={SR},pan=mono|c0=c0",
           "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"]
    t0 = time.monotonic()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    # stderr 在另一條執行緒讀，避免管線塞住
    import threading
    err_chunks: list[bytes] = []
    th = threading.Thread(target=lambda: err_chunks.append(proc.stderr.read()))
    th.start()
    peaks = array.array("b")
    carry = b""
    acc_max, acc_n = 0, 0
    while True:
        buf = proc.stdout.read(CHUNK)
        if not buf:
            break
        buf = carry + buf
        n = len(buf) // 2
        carry = buf[n * 2:]
        samples = array.array("h", buf[:n * 2])
        if sys.byteorder != "little":
            samples.byteswap()
        i = 0
        while i < n:
            take = min(HOP - acc_n, n - i)
            seg = samples[i:i + take]
            m = max(max(seg), -min(seg))
            if m > acc_max:
                acc_max = m
            acc_n += take
            i += take
            if acc_n == HOP:
                peaks.append(min(127, acc_max >> 8))
                acc_max, acc_n = 0, 0
    proc.wait()
    th.join()
    elapsed = time.monotonic() - t0
    stderr = b"".join(err_chunks).decode("utf-8", "replace")
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", stderr)]
    ru_child = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    ru_self = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {"elapsed_s": round(elapsed, 2), "peaks": len(peaks), "peaks_bytes": len(peaks),
            "silences": len(starts), "first_silences": list(zip(starts[:4], ends[:4])),
            "ffmpeg_maxrss_mb": round(ru_child / 1024, 1), "python_maxrss_mb": round(ru_self / 1024, 1),
            "rc": proc.returncode, "peaks_sample": list(peaks[595:606])}


def silence_only(src) -> dict:
    """只改靜音參數時的重跑（-f null）。"""
    t0 = time.monotonic()
    p = subprocess.run([FFMPEG, "-nostdin", "-hide_banner", "-i", str(src), "-map", "0:a:0", "-vn",
                        "-af", "silencedetect=noise=-35dB:d=2", "-f", "null", "-"], capture_output=True, text=True)
    return {"elapsed_s": round(time.monotonic() - t0, 2),
            "silences": len(re.findall(r"silence_start:", p.stderr))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=2)
    a = ap.parse_args()
    src = make(a.hours)
    r = scan(src)
    # 預期：每 10 秒一段 4 秒靜音；30–33 秒的低音量（約 -41dBFS）會和 26–30 秒的靜音合併成 7 秒，
    # 所以每分鐘 6 段 → 每小時 360 段
    r["expected_silences"] = int(a.hours * 360)
    r["silence_only"] = silence_only(src)
    r["source_bytes"] = src.stat().st_size
    print(r)
    save(f"f_audio_scan_{a.hours:g}h", r)


if __name__ == "__main__":
    main()
