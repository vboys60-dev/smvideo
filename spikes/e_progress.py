"""(e) -progress pipe:1 的格式，以及取消（SIGTERM／stdin 'q'／SIGKILL）的行為。

用法：python spikes/e_progress.py
"""
from __future__ import annotations

import signal
import subprocess
import time

from common import FFMPEG, FFPROBE, MEDIA, OUT, run, save

WORK = OUT / "e"
WORK.mkdir(exist_ok=True)
SRC = MEDIA / "src_gop1.mp4"
ENC = ["-map", "0:v:0", "-map", "0:a:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
       "-c:a", "aac", "-b:a", "192k"]


def parse_blocks(text: str) -> list[dict]:
    """每個區塊以 progress=continue|end 結尾。"""
    blocks, cur = [], {}
    for line in text.splitlines():
        k, sep, v = line.partition("=")
        if not sep:
            continue
        cur[k.strip()] = v.strip()
        if k == "progress":
            blocks.append(cur)
            cur = {}
    return blocks


def valid(path) -> dict:
    p = run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], check=False)
    return {"probe_rc": p.returncode, "duration": p.stdout.strip() or None, "err": p.stderr.strip()[:120] or None}


def progress_format() -> dict:
    out = WORK / "progress.mp4"
    p = run([FFMPEG, "-nostdin", "-hide_banner", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats",
             "-ss", "10", "-t", "20", "-i", str(SRC), *ENC, str(out)])
    blocks = parse_blocks(p.stdout)
    copy = run([FFMPEG, "-nostdin", "-hide_banner", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats",
                "-i", str(SRC), "-c", "copy", str(WORK / "progress_copy.mp4")])
    cblocks = parse_blocks(copy.stdout)
    return {"keys": list(blocks[0].keys()), "first": blocks[0], "last": blocks[-1], "n_blocks": len(blocks),
            "interval_s": round(p.elapsed / max(1, len(blocks)), 2),  # type: ignore[attr-defined]
            "copy_first": cblocks[0], "copy_last": cblocks[-1], "copy_blocks": len(cblocks)}


def cancel(method: str) -> dict:
    out = WORK / f"cancel_{method}.mp4"
    nostdin = [] if method == "q" else ["-nostdin"]
    proc = subprocess.Popen([FFMPEG, *nostdin, "-hide_banner", "-y", "-loglevel", "error", "-progress", "pipe:1",
                             "-nostats", "-i", str(SRC), *ENC, str(out)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(3)
    t0 = time.monotonic()
    if method == "sigterm":
        proc.send_signal(signal.SIGTERM)
    elif method == "sigint":
        proc.send_signal(signal.SIGINT)
    elif method == "q":
        proc.stdin.write("q")
        proc.stdin.flush()
    elif method == "sigkill":
        proc.kill()
    try:
        so, se = proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        so, se = proc.communicate()
        method += "(timeout→kill)"
    blocks = parse_blocks(so)
    return {"method": method, "rc": proc.returncode, "exit_after_s": round(time.monotonic() - t0, 3),
            "last_progress": blocks[-1].get("progress") if blocks else None,
            "last_out_time": blocks[-1].get("out_time") if blocks else None,
            "stderr_tail": se.strip().splitlines()[-2:], "output": valid(out)}


def main() -> None:
    fmt = progress_format()
    print("keys:", fmt["keys"])
    print("first:", fmt["first"])
    print("last:", fmt["last"])
    print("copy first/last:", fmt["copy_first"], fmt["copy_last"])
    res = {"format": fmt, "cancel": []}
    for m in ("sigterm", "sigint", "q", "sigkill"):
        r = cancel(m)
        print(r)
        res["cancel"].append(r)
    save("e_progress", res)


if __name__ == "__main__":
    main()
