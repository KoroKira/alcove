"""Derived dashboard covers (2026-12-19 covers lot).

Discovery on the real library (aggregates): the first markdown image
of 4,670 document pads is a relative ../media/page<N>.jpg ref whose
file was never imported, so cover extraction accepted none of them;
every such pad carries an https PDF source_url that still answers.
The cover is therefore rendered from page N of that PDF, served from
/api/pad/{id}/cover after the exact readable boundary, and cached in
pad_covers. These tests pin: the ref parser (no smuggling), the
https-PDF-only derivation rule, page rendering/clamping, previews
equivalence for legacy covers, and owner/workspace isolation.
"""

import io
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException


def _pdf_bytes(pages=3):
    from PIL import Image

    images = [
        Image.new("RGB", (200 + 40 * i, 280), (30 * i, 80, 160))
        for i in range(pages)
    ]
    buf = io.BytesIO()
    images[0].save(buf, format="PDF", save_all=True, append_images=images[1:])
    return buf.getvalue()


# --- parser / derivation rules (unit) -------------------------------------

@pytest.mark.parametrize(
    "url,page",
    [
        ("../media/page0.jpg", 0),
        ("../media/page12.png", 12),
        ("./media/fig3.jpeg", 3),
        ("media/page7.JPG", 7),
        ("../../media/page1390.jpg", 1390),
    ],
)
def test_parse_relative_page_image_valid(url, page):
    from services.pad_cover import parse_relative_page_image

    assert parse_relative_page_image(url) == page


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "https://example.test/media/page0.jpg",
        "//example.test/media/page0.jpg",
        "/media/page0.jpg",
        "../media/page0.jpg?sig=abc",
        "../media/page0.jpg#frag",
        "../media/%2e%2e/page0.jpg",
        "..\\media\\page0.jpg",
        "../other/page0.jpg",
        "../media/page.jpg",
        "../media/0.jpg",
        "../media/page0.gif",
        "../media/page1234567.jpg",
        "data:image/png;base64,AAAA",
        "javascript:alert(1)",
    ],
)
def test_parse_relative_page_image_rejects(url):
    from services.pad_cover import parse_relative_page_image

    assert parse_relative_page_image(url) is None


def test_derived_cover_page_requires_https_pdf_source():
    from services.pad_cover import derived_cover_page

    ref = ["../media/page2.jpg", None]
    assert derived_cover_page(ref, "https://files.example.test/pdf/a/b.pdf") == 2
    # Signed source URLs keep working (query after .pdf).
    assert derived_cover_page(ref, "https://h.example.test/a.pdf?sig=x") == 2
    # Anything else honestly has no derived cover.
    assert derived_cover_page(ref, "http://h.example.test/a.pdf") is None
    assert derived_cover_page(ref, "https://user:pw@h.example.test/a.pdf") is None
    assert derived_cover_page(ref, "https://h.example.test/a.html") is None
    assert derived_cover_page(ref, None) is None
    assert derived_cover_page([None, None], "https://h.example.test/a.pdf") is None
    # HTML candidate is the fallback, markdown order preserved.
    assert derived_cover_page(
        [None, "../media/page5.png"], "https://h.example.test/a.pdf"
    ) == 5


def test_render_pdf_page_jpeg_pages_and_clamp():
    from services.pad_cover import render_pdf_page_jpeg

    data = _pdf_bytes(3)
    first = render_pdf_page_jpeg(data, 0)
    assert first is not None and first.startswith(b"\xff\xd8")
    third = render_pdf_page_jpeg(data, 2)
    assert third is not None and third != first
    # page == len(pdf): 1-based numbering of the last page.
    assert render_pdf_page_jpeg(data, 3) == third
    # Further out is honestly unrenderable, garbage too.
    assert render_pdf_page_jpeg(data, 4) is None
    assert render_pdf_page_jpeg(b"not a pdf", 0) is None


# --- previews + endpoint (integration) -------------------------------------

async def _fixture(session):
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import (
        WorkspaceMemberStore,
        WorkspaceStore,
    )

    suffix = uuid4().hex[:8]
    owner, other, ws, ws2 = uuid4(), uuid4(), uuid4(), uuid4()
    for uid, name in [(owner, "owner"), (other, "other")]:
        session.add(UserStore(
            id=uid, username=f"cov-{name}-{suffix}",
            email=f"cov-{name}-{suffix}@example.test",
        ))
    for wid, name in [(ws, "A"), (ws2, "B")]:
        session.add(WorkspaceStore(
            id=wid, name=f"COV {name} {suffix}", owner_id=owner,
            is_default=False,
        ))
    await session.flush()
    session.add(WorkspaceMemberStore(workspace_id=ws, user_id=owner, role="owner"))
    session.add(WorkspaceMemberStore(workspace_id=ws2, user_id=owner, role="owner"))
    await session.flush()

    def pad(name, content, **kwargs):
        pid = uuid4()
        session.add(PadStore(
            id=pid,
            owner_id=kwargs.pop("owner_id", owner),
            display_name=f"cov {name} {suffix}",
            data={"content": content, "format": "markdown"},
            sharing_policy=kwargs.pop("sharing_policy", "private"),
            whitelist=[], pad_type="document", tags=[],
            workspace_id=kwargs.pop("workspace_id", ws),
            **kwargs,
        ))
        return pid

    pads = {
        # The discovered corpus shape.
        "derived": pad(
            "derived", "intro ![p](../media/page1.jpg) body",
            source_url="https://files.example.test/pdf/a/b.pdf",
            source_type="pdf",
        ),
        # Legacy absolute cover: unchanged.
        "legacy": pad(
            "legacy", "intro ![p](https://example.test/a.png) body",
            source_url="https://files.example.test/pdf/a/b.pdf",
        ),
        # Relative ref but no PDF source: honestly no cover.
        "relative_no_source": pad(
            "rel", "intro ![p](../media/page0.jpg) body",
        ),
        # Absolute HTML cover still wins over a relative markdown ref.
        "html_wins": pad(
            "html",
            'intro ![p](../media/page0.jpg) <img src="https://example.test/h.png">',
            source_url="https://files.example.test/pdf/a/b.pdf",
        ),
        "private_other": pad(
            "private", "intro ![p](../media/page0.jpg) body",
            owner_id=other,
            source_url="https://files.example.test/pdf/a/b.pdf",
        ),
        "trashed": pad(
            "trashed", "intro ![p](../media/page0.jpg) body",
            source_url="https://files.example.test/pdf/a/b.pdf",
            deleted_at=datetime.now(timezone.utc),
        ),
        "other_workspace": pad(
            "ws2", "intro ![p](../media/page0.jpg) body",
            workspace_id=ws2,
            source_url="https://files.example.test/pdf/a/b.pdf",
        ),
    }
    await session.commit()
    return owner, other, ws, ws2, pads


@pytest.mark.integration
async def test_previews_derived_cover_and_equivalence(integration_session):
    from routers.pad_router import get_document_previews

    owner, _other, ws, _ws2, pads = await _fixture(integration_session)
    payload = await get_document_previews(
        user=SimpleNamespace(id=owner), session=integration_session,
        workspace_id=ws,
    )
    images = payload["images"]
    assert images[str(pads["derived"])] == f"/api/pad/{pads['derived']}/cover"
    assert images[str(pads["legacy"])] == "https://example.test/a.png"
    assert images[str(pads["html_wins"])] == "https://example.test/h.png"
    assert str(pads["relative_no_source"]) not in images
    # Isolation: other owner's private pad, trashed pad and the pad in
    # the other workspace never appear in this workspace's previews.
    for key in ("private_other", "trashed", "other_workspace"):
        assert str(pads[key]) not in images
        assert str(pads[key]) not in payload["previews"]


@pytest.mark.integration
async def test_cover_endpoint_renders_caches_and_isolates(
    integration_session, monkeypatch
):
    import services.pad_cover as pad_cover
    from routers.pad_router import get_pad_cover

    owner, other, _ws, _ws2, pads = await _fixture(integration_session)
    fetches = []

    async def fake_fetch(source_url):
        fetches.append(source_url)
        return _pdf_bytes(3)

    monkeypatch.setattr(pad_cover, "_fetch_source_pdf", fake_fetch)

    user = SimpleNamespace(id=owner)
    response = await get_pad_cover(
        pad_id=pads["derived"], user=user, session=integration_session
    )
    assert response.media_type == "image/jpeg"
    assert response.body.startswith(b"\xff\xd8")
    assert response.headers["cache-control"] == "private, max-age=86400"
    assert len(fetches) == 1

    # Second view is served from pad_covers, no refetch.
    again = await get_pad_cover(
        pad_id=pads["derived"], user=user, session=integration_session
    )
    assert again.body == response.body
    assert len(fetches) == 1

    # Cross-owner, trashed and unknown pads are the same plain 404.
    for pad_id, uid in [
        (pads["derived"], other),
        (pads["private_other"], owner),
        (pads["trashed"], owner),
        (uuid4(), owner),
    ]:
        with pytest.raises(HTTPException) as denied:
            await get_pad_cover(
                pad_id=pad_id, user=SimpleNamespace(id=uid),
                session=integration_session,
            )
        assert denied.value.status_code == 404

    # No derivable cover (relative ref, no PDF source): 404, no fetch.
    with pytest.raises(HTTPException) as no_cover:
        await get_pad_cover(
            pad_id=pads["relative_no_source"], user=user,
            session=integration_session,
        )
    assert no_cover.value.status_code == 404
    assert len(fetches) == 1


@pytest.mark.integration
async def test_cover_cache_invalidates_when_source_changes(
    integration_session, monkeypatch
):
    import services.pad_cover as pad_cover
    from database.models.pad_model import PadStore
    from routers.pad_router import get_pad_cover
    from sqlalchemy import update

    owner, _other, _ws, _ws2, pads = await _fixture(integration_session)
    fetches = []

    async def fake_fetch(source_url):
        fetches.append(source_url)
        return _pdf_bytes(3)

    monkeypatch.setattr(pad_cover, "_fetch_source_pdf", fake_fetch)
    user = SimpleNamespace(id=owner)
    await get_pad_cover(
        pad_id=pads["derived"], user=user, session=integration_session
    )
    assert len(fetches) == 1

    await integration_session.execute(
        update(PadStore)
        .where(PadStore.id == pads["derived"])
        .values(source_url="https://files.example.test/pdf/a/other.pdf")
    )
    await integration_session.commit()
    await get_pad_cover(
        pad_id=pads["derived"], user=user, session=integration_session
    )
    assert len(fetches) == 2
    assert fetches[1].endswith("/other.pdf")


# --- memory bounds (2026-12-19 prod OOM contributor) -----------------------

@pytest.mark.parametrize(
    "page_width,page_height",
    [
        (595, 842),      # A4 portrait
        (842, 595),      # A4 landscape
        (200, 4000),     # tall poster/scan: height must cap the scale
        (4000, 200),     # wide banner: width caps it
        (10, 10),        # tiny page upscaled, still bounded
        (10000, 10000),  # huge page: pixel cap binds
        (1, 100000),     # degenerate sliver
    ],
)
def test_render_scale_fits_width_height_and_pixel_bounds(
    page_width, page_height
):
    from services.pad_cover import (
        _MAX_COVER_HEIGHT,
        _MAX_COVER_PIXELS,
        _MAX_COVER_WIDTH,
        _render_scale,
    )

    scale = _render_scale(page_width, page_height)
    assert page_width * scale <= _MAX_COVER_WIDTH + 1e-9
    assert page_height * scale <= _MAX_COVER_HEIGHT + 1e-9
    assert (page_width * scale) * (page_height * scale) <= (
        _MAX_COVER_PIXELS + 1e-6
    )


def _pdf_bytes_dims(width, height):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (width, height), (40, 90, 160)).save(buf, format="PDF")
    return buf.getvalue()


@pytest.mark.parametrize(
    "width,height",
    [(200, 4000), (4000, 200), (1200, 1200)],
)
def test_render_pdf_page_jpeg_output_is_bounded(width, height):
    from PIL import Image

    from services.pad_cover import (
        _MAX_COVER_HEIGHT,
        _MAX_COVER_PIXELS,
        _MAX_COVER_WIDTH,
        render_pdf_page_jpeg,
    )

    jpeg = render_pdf_page_jpeg(_pdf_bytes_dims(width, height), 0)
    assert jpeg is not None and jpeg.startswith(b"\xff\xd8")
    with Image.open(io.BytesIO(jpeg)) as img:
        assert img.width <= _MAX_COVER_WIDTH
        assert img.height <= _MAX_COVER_HEIGHT
        assert img.width * img.height <= _MAX_COVER_PIXELS


async def test_cover_fetch_and_render_share_one_concurrency_cap(monkeypatch):
    """Fetch+render pipelines in flight never exceed the semaphore (2).

    Before the fix the semaphore wrapped only the fetch, so renders
    piled up in the threadpool each pinning a whole PDF. The counter
    here spans fetch start -> render end: if render ran outside the
    cap, later fetches would start while earlier renders still hold
    their PDF and the peak would exceed 2.
    """
    import asyncio
    import threading
    import time

    import services.pad_cover as pad_cover

    monkeypatch.setattr(pad_cover, "_cover_semaphore", asyncio.Semaphore(2))
    monkeypatch.setattr(pad_cover, "_pad_locks", {})
    monkeypatch.setattr(pad_cover, "_negative_cache", {})

    lock = threading.Lock()
    active = 0
    peak = 0

    async def fake_fetch(source_url):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        await asyncio.sleep(0.02)
        return b"%PDF-fake"

    def fake_render(data, page):
        nonlocal active
        time.sleep(0.02)
        with lock:
            active -= 1
        return b"\xff\xd8jpeg"

    monkeypatch.setattr(pad_cover, "_fetch_source_pdf", fake_fetch)
    monkeypatch.setattr(pad_cover, "render_pdf_page_jpeg", fake_render)

    class FakeSession:
        async def get(self, model, pad_id):
            return None

        def add(self, row):
            pass

        async def commit(self):
            pass

        async def rollback(self):
            pass

    results = await asyncio.gather(*[
        pad_cover.get_or_create_cover(
            FakeSession(), uuid4(),
            "https://files.example.test/pdf/a/b.pdf",
            ["../media/page0.jpg"],
        )
        for _ in range(6)
    ])
    assert results == [b"\xff\xd8jpeg"] * 6
    assert peak <= 2
