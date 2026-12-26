"""Range 串流、預覽代理檔、峰值與字幕端點。"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from smartcut.core.cache import cache_for
from smartcut.server import media
from test_server_support import (  # noqa: F401
    client,
    facade,
    fake_core,
    opened,
    project_path,
    wait_job,
)

SIZE = 3 * media.CHUNK_BYTES + 123
CONTENT = (bytes(range(251)) * (SIZE // 251 + 1))[:SIZE]


@pytest.fixture
def video(opened, project_path):  # noqa: F811
    (project_path.parent.parent / "小法課程.mp4").write_bytes(CONTENT)
    return opened


def test_no_range_returns_whole_file(video):
    response = video.get("/media/video")
    assert response.status_code == 200
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-length"] == str(SIZE)
    assert response.headers["content-type"] == "video/mp4"
    assert "content-range" not in response.headers
    assert response.content == CONTENT


@pytest.mark.parametrize(
    ("header", "start", "end"),
    [
        ("bytes=0-0", 0, 0),
        ("bytes=0-99", 0, 99),
        # 跨 1MB 邊界
        (f"bytes={media.CHUNK_BYTES - 5}-{media.CHUNK_BYTES + 5}", media.CHUNK_BYTES - 5, media.CHUNK_BYTES + 5),
        (f"bytes=1000-{2 * media.CHUNK_BYTES + 1000}", 1000, 2 * media.CHUNK_BYTES + 1000),
        ("bytes=100-", 100, SIZE - 1),
        ("bytes=-500", SIZE - 500, SIZE - 1),
        (f"bytes=-{SIZE * 2}", 0, SIZE - 1),
        (f"bytes={SIZE - 1}-", SIZE - 1, SIZE - 1),
        (f"bytes=10-{SIZE + 999}", 10, SIZE - 1),
    ],
    ids=["first", "head", "cross-chunk", "two-chunks", "open-end", "suffix", "long-suffix", "last", "clamped"],
)
def test_range(video, header, start, end):
    response = video.get("/media/video", headers={"Range": header})
    assert response.status_code == 206
    assert response.headers["content-range"] == f"bytes {start}-{end}/{SIZE}"
    assert response.headers["content-length"] == str(end - start + 1)
    assert response.headers["accept-ranges"] == "bytes"
    assert response.content == CONTENT[start : end + 1]


@pytest.mark.parametrize("header", [f"bytes={SIZE}-", f"bytes={SIZE + 5}-{SIZE + 9}", "bytes=-0"])
def test_unsatisfiable_range_is_416(video, header):
    response = video.get("/media/video", headers={"Range": header})
    assert response.status_code == 416
    assert response.headers["content-range"] == f"bytes */{SIZE}"


@pytest.mark.parametrize("header", ["bytes=abc", "bytes=5-2", "items=0-1", "bytes=0-1,5-6", "bytes=-"])
def test_unusable_range_is_ignored(video, header):
    response = video.get("/media/video", headers={"Range": header})
    assert response.status_code == 200
    assert response.headers["content-length"] == str(SIZE)


def test_read_in_one_megabyte_chunks(tmp_path):
    path = tmp_path / "v.bin"
    path.write_bytes(CONTENT)
    sizes = [len(c) for c in media._read(path, 10, 2 * media.CHUNK_BYTES + 7)]
    assert sizes == [media.CHUNK_BYTES, media.CHUNK_BYTES, 7]


def test_video_missing_file(opened, project_path):  # noqa: F811
    (project_path.parent.parent / "小法課程.mp4").unlink()
    response = opened.get("/media/video")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "NOT_FOUND"


def test_video_no_project(client):  # noqa: F811
    assert client.get("/media/video").json()["detail"]["code"] == "NO_PROJECT"


def test_preview_path_keeps_browser_formats(tmp_path):
    for name in ("a.mp4", "a.MOV", "a.m4v", "a.webm"):
        assert media.preview_path(tmp_path / name) == tmp_path / name


@pytest.mark.ffmpeg
@pytest.mark.parametrize("audio_codec", ["aac", "pcm_s16le"])
def test_preview_path_remuxes_mkv(tmp_path, audio_codec):
    source = tmp_path / "-課程 影片.mkv"
    subprocess.run(
        [shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc=s=128x72:d=1:r=10",
         "-f", "lavfi", "-i", "sine=d=1", "-c:v", "libx264", "-c:a", audio_codec, str(source)],
        check=True,
    )  # fmt: skip
    proxy = media.preview_path(source)
    assert proxy != source and proxy.name == media.PREVIEW_NAME and proxy.stat().st_size > 0
    assert b"ftyp" in proxy.read_bytes()[:32]
    before = proxy.stat().st_mtime_ns
    assert media.preview_path(source) == proxy and proxy.stat().st_mtime_ns == before  # 只產生一次
    assert list(proxy.parent.glob("*.part*")) == []


@pytest.mark.ffmpeg
@pytest.mark.parametrize("audio_codec", ["aac", "pcm_s16le"])
def test_preview_path_tags_hevc_as_hvc1(tmp_path, audio_codec):
    ffmpeg = shutil.which("ffmpeg")
    if "libx265" not in subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout:
        pytest.skip("ffmpeg 沒有 libx265")
    source = tmp_path / "hevc.mkv"
    subprocess.run(
        [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=s=128x72:d=1:r=10",
         "-f", "lavfi", "-i", "sine=d=1", "-c:v", "libx265", "-x265-params", "log-level=error",
         "-c:a", audio_codec, str(source)],
        check=True,
    )  # fmt: skip
    stale = cache_for(source).path("preview.mp4")  # 舊版產生的 hev1 代理檔
    stale.write_bytes(b"stale")
    proxy = media.preview_path(source)
    tag = subprocess.run(
        [shutil.which("ffprobe"), "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=codec_tag_string", "-of", "csv=p=0", str(proxy)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    assert proxy != stale and tag == "hvc1"
    assert not stale.exists()


def test_peaks_job_then_data(opened, facade):  # noqa: F811
    response = opened.get("/api/peaks?pps=20")
    assert response.status_code == 202
    job = response.json()
    assert job["kind"] == "peaks"
    assert wait_job(opened, job["id"])["status"] == "done"
    for pps in (100, 20, 4, 1):
        response = opened.get(f"/api/peaks?pps={pps}")
        assert response.status_code == 200
        count = -(-2_202_000 * pps // 1000)
        assert response.headers["content-type"] == "application/octet-stream"
        assert response.headers["x-peaks-pps"] == str(pps)
        assert response.headers["x-duration-ms"] == "2202000"
        assert response.headers["x-peaks-count"] == str(count)
        assert response.content == bytes([pps]) * count
    assert facade.peaks_calls == 1


def test_peaks_read_from_cache(opened, facade, project_path):  # noqa: F811
    from smartcut.core.audio_scan import _store_peaks

    _store_peaks(cache_for(project_path.parent.parent / "小法課程.mp4"), 1000, bytes(range(100)))
    response = opened.get("/api/peaks?pps=100")
    assert response.status_code == 200 and response.content == bytes(range(100))
    assert facade.peaks_calls == 0


def test_peaks_bad_pps(opened):  # noqa: F811
    response = opened.get("/api/peaks?pps=50")
    assert response.status_code == 400 and response.json()["detail"]["code"] == "BAD_REQUEST"
    assert opened.get("/api/peaks").status_code == 422


def test_cues_raw_and_fixed(opened):  # noqa: F811
    project = opened.get("/api/project").json()
    typo = next(t for t in project["typos"] if t["decision"] == "fixed")
    raw = {c["id"]: c for c in opened.get("/api/cues").json()}
    fixed = {c["id"]: c for c in opened.get("/api/cues?fixed=1").json()}
    assert len(raw) == 622
    start, end = typo["char_start"], typo["char_end"]
    assert raw[typo["cue_id"]]["text"][start:end] == typo["original"]
    assert fixed[typo["cue_id"]]["text"][start : start + len(typo["fixed_text"])] == typo["fixed_text"]
    assert opened.get("/api/cues?fixed=2").status_code == 400


def test_cues_missing_srt(opened, project_path):  # noqa: F811
    (project_path.parent.parent / "小法課程.srt").unlink()
    response = opened.get("/api/cues")
    assert response.status_code == 404 and response.json()["detail"]["code"] == "NOT_FOUND"


def test_preview_skips_cover_art(tmp_path, monkeypatch):
    import types
    from pathlib import Path

    source = tmp_path / "課程.mkv"
    source.write_bytes(b"not really mkv")
    seen = []

    def fake_ffmpeg(args, *_rest, **_kw):
        seen.append(args)
        Path(args[-1]).write_bytes(b"mp4")

    monkeypatch.setattr(media, "probe", lambda _p: types.SimpleNamespace(vcodec="h264"))
    monkeypatch.setattr(media, "run_ffmpeg", fake_ffmpeg)
    media.preview_path(source)
    assert seen and "0:V:0" in seen[0] and "0:v:0" not in seen[0]
