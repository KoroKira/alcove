"""Tests for the pure caption/transcript parsers in ingest_router."""
from routers.ingest_router import (
    _is_youtube_url,
    parse_json3_captions,
    parse_vtt_captions,
    _pick_caption_track,
    _caption_fmt_url,
)


def test_json3_captions_concatenates_segments():
    payload = {
        "events": [
            {"segs": [{"utf8": "Bonjour "}, {"utf8": "tout le monde"}]},
            {"segs": [{"utf8": "\n"}]},
            {"segs": [{"utf8": "deuxième ligne"}]},
        ]
    }
    out = parse_json3_captions(payload)
    assert "Bonjour tout le monde" in out
    assert "deuxième ligne" in out
    # the newline-only event is dropped
    assert out.count("\n") == 1


def test_json3_empty_events():
    assert parse_json3_captions({"events": []}) == ""
    assert parse_json3_captions({}) == ""


def test_vtt_strips_headers_timestamps_and_tags():
    vtt = """WEBVTT
Kind: captions
Language: fr

1
00:00:01.000 --> 00:00:03.000
<c>Bonjour</c> à tous

2
00:00:03.000 --> 00:00:05.000
Bonjour à tous
Deuxième phrase
"""
    out = parse_vtt_captions(vtt)
    assert "Bonjour à tous" in out
    assert "Deuxième phrase" in out
    assert "WEBVTT" not in out and "-->" not in out and "<c>" not in out
    # consecutive duplicate line is de-duplicated
    assert out.count("Bonjour à tous") == 1


def test_pick_caption_track_prefers_manual_then_lang():
    info = {
        "subtitles": {"fr": [{"ext": "json3", "url": "MANUAL_FR"}]},
        "automatic_captions": {"fr": [{"ext": "json3", "url": "AUTO_FR"}]},
    }
    track = _pick_caption_track(info)
    assert track[0]["url"] == "MANUAL_FR"


def test_pick_caption_track_falls_back_to_auto_and_any_lang():
    info = {"automatic_captions": {"de": [{"ext": "vtt", "url": "AUTO_DE"}]}}
    track = _pick_caption_track(info)
    assert track[0]["url"] == "AUTO_DE"


def test_pick_caption_track_none_when_absent():
    assert _pick_caption_track({}) is None


def test_caption_fmt_url_prefers_json3():
    fmts = [{"ext": "vtt", "url": "V"}, {"ext": "json3", "url": "J"}]
    assert _caption_fmt_url(fmts) == ("J", "json3")


def test_caption_fmt_url_falls_back_to_first():
    fmts = [{"ext": "srv1", "url": "X"}]
    assert _caption_fmt_url(fmts) == ("X", "srv1")


# ── Podcast / audio URL ingest (lot D) ──────────────────────────────────────

from routers.ingest_router import classify_audio_url, parse_podcast_feed, _title_from_audio_url

_FEED = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
<channel><title>Mon Podcast</title><itunes:author>Studio X</itunes:author>
<item><title>Episode 42 - Les caloducs</title>
<pubDate>Tue, 15 Dec 2026 08:00:00 +0100</pubDate>
<description>&lt;p&gt;Un episode sur &lt;b&gt;la capillarite&lt;/b&gt;.&lt;/p&gt;</description>
<enclosure url="https://cdn.example.com/ep42.mp3" type="audio/mpeg" length="123"/>
</item>
<item><title>Episode 41</title>
<enclosure url="https://cdn.example.com/ep41.mp3" type="audio/mpeg"/></item>
</channel></rss>"""


def test_classify_audio_url():
    assert classify_audio_url("https://x.fr/ep.mp3?token=1") == "audio"
    assert classify_audio_url("https://x.fr/ep.m4a") == "audio"
    assert classify_audio_url("https://x.fr/feed.xml") == "feed"
    assert classify_audio_url("https://x.fr/podcast/feed") == "feed"
    assert classify_audio_url("https://x.fr/episode/42") is None


def test_parse_podcast_feed_latest_episode():
    feed = parse_podcast_feed(_FEED)
    assert feed["title"] == "Episode 42 - Les caloducs"
    assert feed["audio_url"] == "https://cdn.example.com/ep42.mp3"
    assert feed["author"] == "Studio X"
    assert feed["upload_date"] == "20261215"
    assert "capillarite" in feed["description"] and "<" not in feed["description"]


def test_parse_podcast_feed_rejects_garbage():
    assert parse_podcast_feed(b"<html>not a feed</html>") is None
    assert parse_podcast_feed(b"not xml at all") is None


def test_title_from_audio_url():
    assert _title_from_audio_url("https://x.fr/mon-episode_42.mp3") == "mon episode 42"


def test_ingest_audio_endpoint_shape(monkeypatch):
    """POST /api/ingest/audio with fetch+whisper mocked: same shape as
    /youtube so summary/flashcards/RAG actions apply unchanged."""
    import contextlib
    from types import SimpleNamespace
    from uuid import uuid4

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import routers.ingest_router as ingest
    from dependencies import require_auth

    async def fake_fetch(url):
        import os
        import tempfile

        tmpdir = tempfile.mkdtemp(prefix="alcove_audio_test_")
        path = os.path.join(tmpdir, "audio.mp3")
        with open(path, "wb") as handle:
            handle.write(b"fake-audio")
        return {
            "title": "Episode 42", "author": "Studio X", "description": "Desc",
            "upload_date": "20261215", "feed_url": "https://x.fr/feed.xml",
            "source_url": "https://cdn.example.com/ep42.mp3",
            "tmpdir": tmpdir, "path": path, "size": 10, "ext": ".mp3",
        }

    def fake_whisper(path, diarize=False):
        return {
            "transcript": "Bonjour le monde",
            "segments": [{"start": 0.0, "end": 65.0, "text": "Bonjour le monde"}],
            "language": "fr", "diarized": False, "speaker_count": 0,
        }

    async def fake_charge(_user_id):
        return None

    @contextlib.asynccontextmanager
    async def fake_slot(_user_id):
        yield

    monkeypatch.setattr(ingest, "_fetch_audio_source", fake_fetch)
    monkeypatch.setattr(ingest, "_run_whisper", fake_whisper)
    monkeypatch.setattr(ingest, "charge_user", fake_charge)
    monkeypatch.setattr(ingest, "inference_slot", fake_slot)

    app = FastAPI()
    app.include_router(ingest.ingest_router)
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(id=uuid4())
    with TestClient(app) as client:
        resp = client.post("/api/ingest/audio", json={"url": "https://x.fr/feed.xml"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source_type"] == "audio"
    assert body["title"] == "Episode 42"
    assert "[00:00] Bonjour le monde" in body["markdown"]
    assert body["metadata"]["duration"] == 65
    assert body["metadata"]["author"] == "Studio X"
    assert body["metadata"]["transcript_segments"][0]["end"] == 65.0


def test_is_youtube_url_accepts_real_youtube_hosts():
    for url in [
        "https://www.youtube.com/watch?v=abcdefghijk",
        "https://youtube.com/watch?v=abcdefghijk",
        "https://m.youtube.com/watch?v=abcdefghijk",
        "https://music.youtube.com/watch?v=abcdefghijk",
        "https://youtu.be/abcdefghijk",
        "https://www.youtube-nocookie.com/embed/abcdefghijk",
    ]:
        assert _is_youtube_url(url), url


def test_is_youtube_url_rejects_substring_ssrf_bypasses():
    # Regression (issue #69): the old check was `"youtube.com" in url`, so
    # internal URLs merely containing the substring reached yt-dlp.
    for url in [
        "http://keycloak:8080/youtube.com",
        "http://169.254.169.254/latest/meta-data/youtube.com",
        "http://localhost:11434/api/tags?x=youtube.com",
        "https://youtube.com.evil.example/watch?v=abcdefghijk",
        "https://evil.example/?next=youtube.com",
        "https://www.youtube.com@evil.example/watch",
        "ftp://www.youtube.com/watch?v=abcdefghijk",
        "javascript:youtube.com",
        "",
    ]:
        assert not _is_youtube_url(url), url


# ── Lot E: ingest bounds ────────────────────────────────────────────────────

def _fake_pdf_reader(monkeypatch, page_texts):
    import pypdf

    class FakePage:
        def __init__(self, text):
            self._text = text

        def extract_text(self):
            return self._text

    class FakeReader:
        metadata = None
        pages = [FakePage(t) for t in page_texts]

    monkeypatch.setattr(pypdf, "PdfReader", lambda stream: FakeReader())


def test_extract_pdf_caps_pages(monkeypatch):
    from routers.ingest_router import extract_pdf

    _fake_pdf_reader(monkeypatch, [f"page {i}" for i in range(10)])
    _title, text = extract_pdf(b"%PDF-fake", max_pages=3, max_chars=10_000)
    assert "page 2" in text and "page 3" not in text
    assert "tronqué" in text


def test_extract_pdf_caps_chars(monkeypatch):
    from routers.ingest_router import extract_pdf

    _fake_pdf_reader(monkeypatch, ["x" * 5000, "y" * 5000])
    _title, text = extract_pdf(b"%PDF-fake", max_pages=10, max_chars=1000)
    assert len(text) <= 1000 + len("\n\n*[contenu tronqué]*")
    assert "tronqué" in text and "y" not in text


def test_check_zip_expansion_rejects_bomb_and_bad_archive(monkeypatch):
    import io
    import zipfile

    import pytest

    import routers.ingest_router as ingest

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"\x00" * (11 * 1024 * 1024))
    bomb = buf.getvalue()
    assert len(bomb) < 100_000  # tiny upload, huge expansion
    with pytest.raises(RuntimeError):
        ingest._check_zip_expansion(bomb, "evil.docx")

    with pytest.raises(RuntimeError):
        ingest._check_zip_expansion(b"not a zip", "evil.docx")

    # Entry-count cap.
    monkeypatch.setattr(ingest, "_ZIP_MAX_ENTRIES", 2)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(3):
            zf.writestr(f"f{i}.xml", b"<x/>")
    with pytest.raises(RuntimeError):
        ingest._check_zip_expansion(buf.getvalue(), "many.docx")

    # A normal small docx passes; non-zip formats are not inspected.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", b"<x>bonjour</x>")
    ingest._check_zip_expansion(buf.getvalue(), "ok.docx")
    ingest._check_zip_expansion(b"plain text", "notes.txt")


def test_markitdown_output_capped(monkeypatch):
    import sys
    import types

    import routers.ingest_router as ingest

    fake = types.ModuleType("markitdown")

    class FakeMarkItDown:
        def convert(self, path):
            return types.SimpleNamespace(
                title="Titre", text_content="x" * (ingest._MAX_CHARS + 50_000)
            )

    fake.MarkItDown = FakeMarkItDown
    monkeypatch.setitem(sys.modules, "markitdown", fake)
    title, text = ingest._markitdown_convert(b"hello", "notes.txt")
    assert title == "Titre"
    assert len(text) <= ingest._MAX_CHARS + len("\n\n*[contenu tronqué]*")
    assert text.endswith("*[contenu tronqué]*")


def test_persist_pdf_dedup_and_quota(tmp_path, monkeypatch):
    import os

    import routers.ingest_router as ingest

    monkeypatch.setattr(ingest, "SYNC_DIR", str(tmp_path))
    data = b"%PDF-" + b"x" * 100
    first = ingest._persist_pdf(data, "user-1")
    second = ingest._persist_pdf(data, "user-1")
    assert first == second and first.endswith(".pdf")
    folder = tmp_path / "_files" / "user-1"
    assert len(os.listdir(folder)) == 1  # dedup: one copy only

    # Quota: a distinct PDF past the byte quota is not kept (ingest
    # still succeeds without a stored source), dedup still hits.
    monkeypatch.setattr(ingest, "_PDF_PERSIST_QUOTA_BYTES", 150)
    assert ingest._persist_pdf(b"%PDF-" + b"y" * 100, "user-1") is None
    assert ingest._persist_pdf(data, "user-1") == first
    assert len(os.listdir(folder)) == 1


def test_run_bounded_timeout_holds_slot_until_thread_ends():
    import asyncio
    import threading

    import pytest
    from fastapi import HTTPException

    import routers.ingest_router as ingest

    release = threading.Event()

    def blocking():
        release.wait(timeout=10)
        return "done"

    async def scenario():
        semaphore = asyncio.Semaphore(1)
        with pytest.raises(HTTPException) as exc:
            await ingest._run_bounded(
                blocking, semaphore=semaphore, timeout=0.05,
                detail="trop long",
            )
        assert exc.value.status_code == 504
        # The zombie thread still holds the slot.
        assert semaphore.locked()
        release.set()
        for _ in range(100):
            if not semaphore.locked():
                break
            await asyncio.sleep(0.01)
        assert not semaphore.locked()

    asyncio.run(scenario())


def test_disk_reservation_refuses_when_full(monkeypatch):
    import types

    import pytest
    from fastapi import HTTPException

    import routers.ingest_router as ingest

    monkeypatch.setattr(
        ingest.shutil, "disk_usage",
        lambda path: types.SimpleNamespace(free=1024),
    )
    with pytest.raises(HTTPException) as exc:
        with ingest._disk_reservation(10 * 1024 * 1024):
            pass
    assert exc.value.status_code == 507
    assert ingest._reserved_disk_bytes == 0


def _fake_yt_dlp(monkeypatch, info):
    import os
    import sys
    import types

    captured = {}

    class FakeYDL:
        def __init__(self, opts):
            captured["opts"] = opts

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            captured.setdefault("downloads", []).append(download)
            if download:
                path = captured["opts"]["outtmpl"].replace("%(ext)s", "opus")
                with open(path, "wb") as handle:
                    handle.write(b"audio")
            return dict(info)

        def prepare_filename(self, info_dict):
            return captured["opts"]["outtmpl"].replace("%(ext)s", "opus")

    fake = types.ModuleType("yt_dlp")
    fake.YoutubeDL = FakeYDL
    monkeypatch.setitem(sys.modules, "yt_dlp", fake)
    return captured


def test_ytdlp_info_opts_bounded(monkeypatch):
    import routers.ingest_router as ingest

    captured = _fake_yt_dlp(monkeypatch, {"title": "x"})
    ingest._extract_youtube_info("https://www.youtube.com/watch?v=abcdefghijk&list=PLx")
    opts = captured["opts"]
    assert opts["noplaylist"] is True
    assert opts["socket_timeout"] == ingest._YTDLP_SOCKET_TIMEOUT
    assert opts["skip_download"] is True


def test_ytdlp_download_rejects_long_and_live_before_fetch(monkeypatch):
    import pytest

    import routers.ingest_router as ingest

    captured = _fake_yt_dlp(monkeypatch, {"duration": 3 * 3600})
    with pytest.raises(ValueError):
        ingest._download_audio("https://youtu.be/abcdefghijk")
    # Metadata only: no download was attempted.
    assert captured["downloads"] == [False]

    captured = _fake_yt_dlp(monkeypatch, {"is_live": True, "duration": None})
    with pytest.raises(ValueError):
        ingest._download_audio("https://youtu.be/abcdefghijk")
    assert captured["downloads"] == [False]


def test_ytdlp_download_bounded_opts(monkeypatch):
    import os
    import shutil

    import routers.ingest_router as ingest

    monkeypatch.setattr(ingest, "_DISK_RESERVE_BYTES", 0)
    captured = _fake_yt_dlp(monkeypatch, {"duration": 600})
    path = ingest._download_audio("https://youtu.be/abcdefghijk")
    try:
        assert os.path.isfile(path)
        opts = captured["opts"]
        assert opts["noplaylist"] is True
        assert opts["max_filesize"] == ingest._YT_MAX_FILESIZE_BYTES
        assert opts["socket_timeout"] == ingest._YTDLP_SOCKET_TIMEOUT
        assert captured["downloads"] == [False, True]
    finally:
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)


def test_transcribe_duration_cap():
    import pytest

    import routers.ingest_router as ingest

    ingest._check_transcribe_duration(3600)
    ingest._check_transcribe_duration(None)
    with pytest.raises(ValueError):
        ingest._check_transcribe_duration(ingest._MAX_TRANSCRIBE_SECONDS + 1)
    assert ingest._probe_media_duration("/nonexistent/file.mp3") is None


def test_cap_segments():
    import routers.ingest_router as ingest

    segments = [{"start": float(i), "end": float(i + 1), "text": "x" * 100}
                for i in range(10)]
    capped = ingest._cap_segments(segments, max_chars=250)
    assert len(capped) == 2


def test_fetch_audio_source_streams_to_disk(monkeypatch):
    import asyncio
    import os
    import shutil

    import routers.ingest_router as ingest

    monkeypatch.setattr(ingest, "_DISK_RESERVE_BYTES", 0)
    monkeypatch.setattr(ingest, "_AUDIO_URL_MAX_BYTES", 1024 * 1024)

    async def fake_stream(url, handle, **kwargs):
        handle.write(b"fake-episode")
        return 200, {"content-type": "audio/mpeg"}, len(b"fake-episode")

    monkeypatch.setattr(ingest, "get_public_url_to_file", fake_stream)

    async def scenario():
        monkeypatch.setattr(
            ingest, "_download_semaphore", asyncio.Semaphore(2)
        )
        return await ingest._fetch_audio_source("https://x.fr/ep42.mp3")

    source = asyncio.run(scenario())
    try:
        assert source["size"] == len(b"fake-episode")
        assert source["path"].endswith(".mp3")
        with open(source["path"], "rb") as handle:
            assert handle.read() == b"fake-episode"
        assert "data" not in source  # never held in memory
    finally:
        shutil.rmtree(source["tmpdir"], ignore_errors=True)
    assert not os.path.exists(source["tmpdir"])


def test_render_cover_bounded_timeout_is_best_effort(monkeypatch):
    import asyncio
    import time

    import routers.ingest_router as ingest
    import services.pad_cover as pad_cover

    monkeypatch.setattr(ingest, "_COVER_RENDER_TIMEOUT", 0.05)
    monkeypatch.setattr(ingest, "render_pdf_cover", lambda data: time.sleep(0.5))

    async def scenario():
        monkeypatch.setattr(pad_cover, "cover_semaphore", asyncio.Semaphore(1))
        result = await ingest._render_cover_bounded(b"%PDF-fake")
        await asyncio.sleep(0.6)  # let the zombie render thread finish
        return result

    assert asyncio.run(scenario()) is None
