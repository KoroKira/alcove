"""Materialized dashboard previews (2026-12-19 perf lot).

The previews projection used to detoast and regex-scan every pad's
full content on each dashboard open (~12.5 s cold on the real
5,320-pad library). Excerpt + cover candidates are now maintained
in preview_* columns by the pads_preview_refresh trigger, applying
the exact legacy expressions. These tests pin the equivalence:
for every fixture pad, the materialized row equals the legacy
in-query extraction, including an image 200 KB deep (the case a
bounded-prefix scan would have silently dropped), and a row forced
back to preview_computed=false falls back to the legacy extraction
instead of serving stale columns.
"""

from uuid import uuid4

import pytest
from sqlalchemy import text

LEGACY_SQL = text(
    r"""
    SELECT id,
           left(ltrim(coalesce(data ->> 'content', ''), E' \t\n\r'), 1200)
               AS content_prefix,
           substring(coalesce(data ->> 'content', ''),
                     '!\[[^\]]*\]\(\s*<?([^)>\s]+)') AS markdown_image,
           substring(coalesce(data ->> 'content', ''),
                     '(?i)<img\y[^>]*\ysrc=["'']([^"'']+)') AS html_image,
           preview_computed
    FROM pad_ws.pads WHERE id = ANY(:ids)
    """
)


@pytest.mark.integration
async def test_materialized_previews_match_legacy_extraction(integration_session):
    from application.pads import PadQueryService
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore

    suffix = uuid4().hex[:8]
    owner, ws = uuid4(), uuid4()
    integration_session.add(UserStore(
        id=owner, username=f"prev-{suffix}",
        email=f"prev-{suffix}@example.test",
    ))
    integration_session.add(WorkspaceStore(
        id=ws, name=f"Prev {suffix}", owner_id=owner, is_default=False,
    ))
    await integration_session.flush()
    integration_session.add(WorkspaceMemberStore(
        workspace_id=ws, user_id=owner, role="owner",
    ))
    await integration_session.flush()

    deep = "x" * 200_000 + "\n\n![deep](https://example.test/deep.png)\n"
    fixtures = {
        "md-first": ("document", {
            "content": "hello ![a](https://example.test/a.png) tail",
            "format": "markdown",
        }),
        "md-deep": ("document", {"content": deep, "format": "markdown"}),
        "md-data-then-html": ("document", {
            "content": (
                "![x](data:image/png;base64,AAAA) "
                '<img src="https://example.test/b.png">'
            ),
            "format": "markdown",
        }),
        "html-only": ("document", {
            "content": 'text <IMG alt="x" SRC=\'https://example.test/c.png\'>',
            "format": "markdown",
        }),
        "no-image": ("document", {
            "content": "plain text, no image at all", "format": "markdown",
        }),
        "leading-space": ("document", {
            "content": " " * 2000 + "\n\t real start ![a](/api/files/1.png)",
            "format": "markdown",
        }),
        "empty": ("document", {"content": "", "format": "markdown"}),
        "api-image": ("document", {
            "content": "![a](/api/files/42.png)", "format": "markdown",
        }),
        "kanban": ("kanban", {
            "columns": [{"id": "c1", "title": "Todo", "cards": []}],
        }),
    }
    ids = {}
    for name, (pad_type, data) in fixtures.items():
        pid = uuid4()
        ids[name] = pid
        integration_session.add(PadStore(
            id=pid, owner_id=owner, display_name=f"prev {name} {suffix}",
            data=data, sharing_policy="private", whitelist=[],
            pad_type=pad_type, tags=[], workspace_id=ws,
        ))
    await integration_session.commit()

    async def preview_rows():
        rows = await PadQueryService(
            integration_session
        ).list_accessible_preview_rows(owner, workspace_id=ws)
        return {row["id"]: row for row in rows if row["id"] in set(ids.values())}

    async def legacy_rows():
        result = await integration_session.execute(
            LEGACY_SQL, {"ids": list(ids.values())}
        )
        return {row.id: row for row in result}

    rows, legacy = await preview_rows(), await legacy_rows()
    assert set(rows) == set(ids.values())
    for name, pid in ids.items():
        pad_type = fixtures[name][0]
        # Trigger materialized every row on insert.
        assert legacy[pid].preview_computed is True, name
        if pad_type == "document":
            assert rows[pid]["content_prefix"] == legacy[pid].content_prefix, name
            assert rows[pid]["markdown_image"] == legacy[pid].markdown_image, name
            assert rows[pid]["html_image"] == legacy[pid].html_image, name
        else:
            # Non-documents: structured data passthrough, empty
            # projection (the router summarizes structured data and
            # never reads the excerpt/cover columns for them).
            assert rows[pid]["structured_data"] == fixtures[name][1], name
            assert rows[pid]["content_prefix"] == "", name
            assert rows[pid]["markdown_image"] is None, name

    # Spot-check the cases that matter, not just self-consistency.
    assert rows[ids["md-deep"]]["markdown_image"] == "https://example.test/deep.png"
    assert rows[ids["md-data-then-html"]]["markdown_image"].startswith("data:")
    assert rows[ids["md-data-then-html"]]["html_image"] == "https://example.test/b.png"
    assert rows[ids["html-only"]]["html_image"] == "https://example.test/c.png"
    assert rows[ids["no-image"]]["markdown_image"] is None
    assert rows[ids["leading-space"]]["content_prefix"].startswith("real start")
    assert rows[ids["empty"]]["content_prefix"] == ""

    # A data update refreshes the projection (trigger), no stale cover.
    await integration_session.execute(text(
        "UPDATE pad_ws.pads SET data = :data WHERE id = :id"
    ), {
        "id": ids["md-first"],
        "data": '{"content": "new ![b](https://example.test/new.png)",'
                ' "format": "markdown"}',
    })
    await integration_session.commit()
    rows = await preview_rows()
    assert rows[ids["md-first"]]["markdown_image"] == "https://example.test/new.png"
    assert rows[ids["md-first"]]["content_prefix"].startswith("new ")

    # Forced uncomputed row with stale columns: reader must fall back
    # to the legacy extraction, never serve the stale values.
    await integration_session.execute(text(
        "UPDATE pad_ws.pads SET preview_computed = false,"
        " preview_prefix = 'STALE', preview_image_md = 'https://stale.test/x.png'"
        " WHERE id = :id"
    ), {"id": ids["no-image"]})
    await integration_session.commit()
    rows, legacy = await preview_rows(), await legacy_rows()
    pid = ids["no-image"]
    assert rows[pid]["content_prefix"] == legacy[pid].content_prefix
    assert rows[pid]["markdown_image"] is None
