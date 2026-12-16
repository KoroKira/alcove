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
        return {
            "title": "Episode 42", "author": "Studio X", "description": "Desc",
            "upload_date": "20261215", "feed_url": "https://x.fr/feed.xml",
            "source_url": "https://cdn.example.com/ep42.mp3",
            "data": b"fake-audio", "ext": ".mp3",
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
