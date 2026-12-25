"""audio_scan 靜音 stderr 解析與快取鍵回歸測試。"""

from __future__ import annotations

from smartcut.core.audio_scan import _CACHE_VERSION, _SilenceCollector, _silence_name
from smartcut.core.cache import params_hash
from smartcut.core.models import SilenceSettings, Span


def test_silence_collector_parses_ffmpeg9_and_legacy_prefixes() -> None:
    collector = _SilenceCollector()
    lines = [
        "[Parsed_silencedetect_0 @ 0x804c24d80] silence_start: 0",
        "[Parsed_silencedetect_0 @ 0x804c24d80] silence_end: 1.5 | silence_duration: 1.5",
        "[other @ 0x1] silence_start: 2.0",
        "[silencedetect @ 0x55a1b2c3d4e0] silence_start: 3.0",
        "[silencedetect @ 0x55a1b2c3d4e0] silence_end: 4.25 | silence_duration: 1.25",
    ]
    for line in lines:
        collector.feed(line)

    assert collector.spans(origin_s=0.0, duration_ms=5000) == [
        Span(start_ms=0, end_ms=1500),
        Span(start_ms=3000, end_ms=4250),
    ]


def test_silence_cache_key_invalidates_v1_without_changing_peaks_version() -> None:
    params = SilenceSettings()
    v1_key = {"version": 1, "noise_db": params.noise_db, "min_dur_ms": params.min_dur_ms}
    assert _CACHE_VERSION == 1
    assert _silence_name(params) != f"silence-{params_hash(v1_key)}.json"
