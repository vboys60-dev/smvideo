"""T12：probe、關鍵影格、音訊掃描（用幾秒鐘就能產生的小型合成影片）。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from smartcut.core import audio_scan
from smartcut.core.audio_scan import PEAK_LEVELS, detect_silence, load_peaks, scan_audio
from smartcut.core.cache import Cache, cache_for
from smartcut.core.ffbin import find_ffmpeg
from smartcut.core.keyframes import gop_stats, list_frame_times_us, list_keyframes
from smartcut.core.models import SilenceSettings
from smartcut.core.probe import probe
from smartcut.core.progress import Cancelled, CancelToken, Progress
from smartcut.core.runner import FFmpegError

pytestmark = pytest.mark.ffmpeg

DURATION_MS = 20_000
SILENCES = [(3000, 6000), (10_000, 14_000), (17_500, 20_000)]  # 最後一段延續到片尾
PARAMS = SilenceSettings()


def ffmpeg(*args: str) -> None:
    subprocess.run([str(find_ffmpeg().ffmpeg), "-nostdin", "-v", "error", "-y", *args], check=True)


def tone_expr() -> str:
    quiet = "+".join(f"gte(t,{a / 1000})*lt(t,{b / 1000})" for a, b in SILENCES)
    return f"aevalsrc='if({quiet},0,0.25*sin(2*PI*440*t))':s=48000:d={DURATION_MS / 1000}"


@pytest.fixture(scope="module")
def media(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("media")
    video = f"testsrc2=size=160x120:rate=10:duration={DURATION_MS / 1000}"
    ffmpeg(
        "-f", "lavfi", "-i", video, "-f", "lavfi", "-i", tone_expr(),
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-g", "20", "-keyint_min", "20", "-sc_threshold", "0", "-bf", "2",
        "-c:a", "aac", "-b:a", "96k", str(out / "clip.mp4"),
    )  # fmt: skip
    ffmpeg("-i", str(out / "clip.mp4"), "-c", "copy", str(out / "clip.mkv"))
    ffmpeg("-i", str(out / "clip.mp4"), "-c", "copy", str(out / "clip.ts"))
    ffmpeg("-i", str(out / "clip.mp4"), "-an", "-c", "copy", str(out / "mute.mp4"))
    # 只有右聲道有聲音
    ffmpeg("-f", "lavfi", "-i", tone_expr(), "-af", "pan=stereo|c0=0*c0|c1=c0", str(out / "right.wav"))
    ffmpeg("-f", "lavfi", "-i", video, "-i", str(out / "right.wav"), "-c:v", "libx264",
           "-preset", "ultrafast", "-c:a", "pcm_s16le", str(out / "right.mov"))  # fmt: skip
    # 音訊比視訊晚 2 秒開始
    ffmpeg("-i", str(out / "clip.mp4"), "-itsoffset", "2", "-i", str(out / "clip.mp4"),
           "-map", "0:v", "-map", "1:a", "-c", "copy", str(out / "late.mkv"))  # fmt: skip
    return out


def origin_offset_ms(path: Path) -> int:
    """原始 pts 0（clip.mp4 的開頭）落在媒體時間軸的哪裡：等於 -format.start_time。"""
    out = subprocess.run(
        [str(find_ffmpeg().ffprobe), "-v", "error", "-select_streams", "v:0", "-show_entries",
         "format=start_time:stream=start_time", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    video_start, format_start = float(out[0]), float(out[-1])
    return round((video_start - format_start) * 1000)


def assert_silences(found, offset_ms: int = 0, tolerance: int = 50) -> None:
    assert len(found) == len(SILENCES), found
    for span, (start, end) in zip(found, SILENCES):
        assert abs(span.start_ms - start - offset_ms) <= tolerance, found
        assert abs(span.end_ms - min(end + offset_ms, DURATION_MS + offset_ms)) <= tolerance, found


def test_probe(media: Path) -> None:
    info = probe(media / "clip.mp4")
    assert info.duration_ms == pytest.approx(DURATION_MS, abs=50)
    assert (info.fps_num, info.fps_den, info.vfr) == (10, 1, False)
    assert (info.width, info.height, info.vcodec, info.acodec) == (160, 120, "h264", "aac")
    assert (info.audio_rate, info.audio_channels) == (48000, 1)
    assert info.bitrate and "mp4" in info.format_name
    assert info.gop_max_ms is None

    mute = probe(media / "mute.mp4")
    assert (mute.acodec, mute.audio_rate, mute.audio_channels) == (None, None, None)


def test_probe_rotated_swaps_size(media: Path, tmp_path: Path) -> None:
    ffmpeg("-display_rotation", "90", "-i", str(media / "clip.mp4"), "-c", "copy", str(tmp_path / "r.mp4"))
    info = probe(tmp_path / "r.mp4")
    assert (info.width, info.height) == (120, 160)


def test_probe_errors(media: Path, tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        probe(tmp_path / "no.mp4")
    with pytest.raises(ValueError, match="沒有視訊"):
        probe(media / "right.wav")
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video" * 100)
    with pytest.raises(ValueError):
        probe(junk)


@pytest.mark.parametrize("name", ["clip.mp4", "clip.mkv", "clip.ts"])
def test_keyframes_match_gop(media: Path, name: str) -> None:
    path = media / name
    offset = origin_offset_ms(path)
    keys = list_keyframes(path)
    assert len(keys) == 10
    assert all(abs(k - (offset + i * 2000)) <= 1 for i, k in enumerate(keys)), keys
    assert gop_stats(keys) == (2000, 2000)
    frames = list_frame_times_us(path)
    assert len(frames) == 200
    assert abs(frames[1] - frames[0] - 100_000) <= 1000


def test_keyframes_cache(media: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = cache_for(media / "clip.mp4")
    keys = list_keyframes(media / "clip.mp4", cache)
    assert cache.path("keyframes.json").is_file()
    monkeypatch.setattr("smartcut.core.keyframes._scan_packets", lambda _: pytest.fail("應該讀快取"))
    assert list_keyframes(media / "clip.mp4", cache) == keys
    assert len(list_frame_times_us(media / "clip.mp4", cache)) == 200


def test_gop_stats() -> None:
    assert gop_stats([]) == (0, 0)
    assert gop_stats([5]) == (0, 0)
    assert gop_stats([0, 1000, 2000, 10_000]) == (8000, 1000)


@pytest.mark.parametrize("name", ["clip.mp4", "clip.mkv", "clip.ts", "right.mov"])
def test_scan_audio(media: Path, name: str) -> None:
    path = media / name
    offset = origin_offset_ms(path)
    events: list[Progress] = []
    peaks, silences = scan_audio(path, PARAMS, on_progress=events.append)
    assert_silences(silences, offset)
    assert events[-1].fraction == 1.0

    base = peaks.read(100)
    assert len(base) == -(-peaks.duration_ms // 10)
    assert len(base) == pytest.approx(peaks.duration_ms / 10, rel=0.01)
    assert set(PEAK_LEVELS) == set(peaks.files)
    for pps in (20, 4, 1):
        data = peaks.read(pps)
        assert len(data) == -(-peaks.duration_ms * pps // 1000)
        assert max(data) == max(base)
    assert max(base) <= 127 and max(base) > 10
    # 第一段靜音結束、聲音回來的位置要對得上時間軸
    onset = next(i for i in range(450, len(base)) if base[i] > 3) * 10
    assert abs(onset - (6000 + offset)) <= 50
    assert max(base[(3200 + offset) // 10 : (5800 + offset) // 10]) <= 1
    with pytest.raises(KeyError):
        peaks.read(50)


def test_scan_audio_late_audio_stream(media: Path) -> None:
    peaks, silences = scan_audio(media / "late.mkv", PARAMS)
    base = peaks.read(100)
    assert max(base[:190]) == 0 and base[210] > 10  # 前 2 秒沒有音訊
    assert abs(silences[0].start_ms - 5000) <= 50 and abs(silences[0].end_ms - 8000) <= 50


def test_downmix_happens_after_silencedetect(tmp_path: Path) -> None:
    """左右聲道反相：混成單聲道後是 0，但兩個聲道都有聲音，不能判成靜音。"""
    out = tmp_path / "anti.wav"
    ffmpeg("-f", "lavfi", "-i", "sine=duration=5", "-af", "pan=stereo|c0=c0|c1=-1*c0", str(out))
    peaks, silences = scan_audio(out, PARAMS)
    assert silences == [] and max(peaks.read(100)) <= 1


def test_timestamp_gap_keeps_peaks_aligned(tmp_path: Path) -> None:
    out = tmp_path / "gap.mkv"
    ffmpeg("-f", "lavfi", "-i", "sine=duration=6", "-af", "asetpts=if(gte(T\\,3)\\,PTS+2/TB\\,PTS)",
           "-c:a", "pcm_s16le", str(out))  # fmt: skip
    base = scan_audio(out, PARAMS)[0].read(100)
    assert len(base) == 800
    assert base[290] > 10 and max(base[310:490]) <= 1 and base[510] > 10


def test_scan_audio_cache(media: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = media / "clip.mp4"
    cache = cache_for(path)
    assert load_peaks(cache) is None
    peaks, silences = scan_audio(path, PARAMS, cache)
    assert load_peaks(cache) == peaks
    assert cache.path("peaks-100.bin").stat().st_size == len(peaks.read(100))

    real = audio_scan._execute
    commands: list[list[str]] = []

    def spy(cmd, **kwargs):
        commands.append(cmd)
        return real(cmd, **kwargs)

    monkeypatch.setattr(audio_scan, "_execute", spy)
    again, same = scan_audio(path, SilenceSettings(keep_ms=900), cache)
    assert same == silences and again.read(100) == peaks.read(100) and not commands

    # 改靜音參數：只重跑 silencedetect
    _, longer = scan_audio(path, SilenceSettings(min_dur_ms=3500), cache)
    assert len(commands) == 1 and "null" in commands[0]
    assert len(longer) == 1
    assert detect_silence(path, SilenceSettings(min_dur_ms=3500), cache) == longer
    assert len(commands) == 1
    assert len(list(cache.dir.glob("silence-*.json"))) == 2

    cache.path("peaks-4.bin").write_bytes(b"")  # 毀損就重算
    healed, _ = scan_audio(path, PARAMS, cache)
    assert len(commands) == 2 and len(healed.read(4)) == 80


@pytest.mark.parametrize("name", ["clip.mp4", "clip.mkv"])
def test_detect_silence(media: Path, name: str) -> None:
    events: list[Progress] = []
    silences = detect_silence(media / name, PARAMS, on_progress=events.append)
    assert_silences(silences, origin_offset_ms(media / name))
    assert events[-1].fraction == 1.0 and all(0 <= e.fraction <= 1 for e in events)


def test_no_audio(media: Path, tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    peaks, silences = scan_audio(media / "mute.mp4", PARAMS, cache)
    assert silences == [] and all(peaks.read(pps) == b"" for pps in PEAK_LEVELS)
    assert detect_silence(media / "mute.mp4", PARAMS) == []


@pytest.mark.parametrize("func", [scan_audio, detect_silence])
def test_scan_cancel(media: Path, tmp_path: Path, func) -> None:
    token = CancelToken()
    cache = Cache(tmp_path)
    with pytest.raises(Cancelled):
        func(media / "clip.mp4", PARAMS, cache, lambda _: token.cancel(), token)
    assert not list(tmp_path.iterdir())  # 不留下半套快取


def test_scan_broken_audio_raises(media: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(audio_scan, "_filter", lambda _: "nosuchfilter")
    with pytest.raises(FFmpegError):
        scan_audio(media / "clip.mp4", PARAMS, Cache(tmp_path))
    assert not list(tmp_path.iterdir())
