"""Isolated tests for export fidelity and archive path safety."""

import base64
import io
import json
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace

from application.pad_exports import build_export_zip, build_pad_export_files


def _pad(*, id: str, name: str, pad_type: str, data: dict, folder: str | None = None, **extra):
    now = datetime(2026, 10, 22, tzinfo=timezone.utc)
    fields = dict(
        id=id,
        display_name=name,
        pad_type=pad_type,
        data=data,
        folder=folder,
        tags=["work"],
        theme=None,
        is_scratch=False,
        sharing_policy="private",
        whitelist=["someone-else"],
        thumbnail_url=None,
        source_url=None,
        created_at=now,
        updated_at=now,
        deleted_at=None,
    )
    fields.update(extra)
    return SimpleNamespace(**fields)


def _user():
    now = datetime(2026, 10, 22, tzinfo=timezone.utc)
    fields = dict(
        id="u1111111-0000-0000-0000-000000000001",
        username="demo",
        email="demo@example.org",
        name="Demo",
        folders=[{"name": "Work"}],
        open_pads=["a1111111-0000-0000-0000-000000000001"],
        last_selected_pad="a1111111-0000-0000-0000-000000000001",
        roles=["admin"],
        created_at=now,
        updated_at=now,
    )
    return SimpleNamespace(**fields)


def test_exports_each_pad_type_without_losing_content_or_colliding():
    pads = [
        _pad(id="a1111111-0000-0000-0000-000000000001", name="Plan", pad_type="document", data={"content": "# Plan", "format": "markdown"}, folder="Work/Ideas"),
        _pad(id="a2222222-0000-0000-0000-000000000002", name="Plan", pad_type="document", data={"content": "\\section{Plan}", "format": "latex"}, folder="Work/Ideas"),
        _pad(id="a3333333-0000-0000-0000-000000000003", name="Sketch", pad_type="canvas", data={"elements": [{"id": "shape-1"}]}),
        _pad(id="a4444444-0000-0000-0000-000000000004", name="Sprint", pad_type="kanban", data={"columns": [{"id": "todo"}]}),
        _pad(id="a5555555-0000-0000-0000-000000000005", name="Timeline", pad_type="gantt", data={"tasks": [{"id": "task-1"}]}),
        _pad(id="a6666666-0000-0000-0000-000000000006", name="Equation", pad_type="latex", data={"source": "x^2"}),
        _pad(id="a7777777-0000-0000-0000-000000000007", name="Legacy equation", pad_type="latex", data={"content": "legacy x^2", "format": "latex"}),
    ]

    files = dict(build_pad_export_files(pads))

    assert "Work/Ideas/Plan--a1111111-0000-0000-0000-000000000001.md" in files
    assert files["Work/Ideas/Plan--a1111111-0000-0000-0000-000000000001.md"] == "# Plan"
    assert files["Work/Ideas/Plan--a2222222-0000-0000-0000-000000000002.tex"] == "\\section{Plan}"
    assert json.loads(files["Sketch--a3333333-0000-0000-0000-000000000003.excalidraw"]) == pads[2].data

    kanban = json.loads(files["Sprint--a4444444-0000-0000-0000-000000000004.json"])
    assert kanban["schema"] == "alcove.pad-export/v1"
    assert kanban["pad"]["pad_type"] == "kanban"
    assert kanban["data"] == pads[3].data
    gantt = json.loads(files["Timeline--a5555555-0000-0000-0000-000000000005.json"])
    assert gantt["data"] == pads[4].data
    assert files["Equation--a6666666-0000-0000-0000-000000000006.tex"] == "x^2"
    assert files["Legacy_equation--a7777777-0000-0000-0000-000000000007.tex"] == "legacy x^2"

    # Every pad also has a lossless envelope with full metadata and data,
    # so documents/canvas round-trip too, not just structured pads.
    for pad in pads:
        manifest_entry = next(
            item for item in json.loads(files["manifest.json"])["pads"]
            if item["id"] == pad.id
        )
        envelope = json.loads(files[manifest_entry["envelope_file"]])
        assert envelope["schema"] == "alcove.pad-export/v1"
        assert envelope["data"] == pad.data
        assert envelope["pad"]["tags"] == ["work"]
        assert envelope["pad"]["created_at"] is not None
        assert "whitelist" not in envelope["pad"]

    manifest = json.loads(files["manifest.json"])
    assert manifest["schema"] == "alcove.export/v2"
    assert manifest["exported_at"]
    assert manifest["counts"] == {"pads": len(pads), "trashed_pads": 0, "attachments": 0}
    assert len(manifest["pads"]) == len(pads)
    assert {item["id"] for item in manifest["pads"]} == {pad.id for pad in pads}
    assert "README.md" in files


def test_export_paths_cannot_escape_archive_root():
    pad = _pad(
        id="b1111111-0000-0000-0000-000000000001",
        name="../../private/report",
        pad_type="document",
        data={"content": "safe"},
        folder="../../outside/../notes",
    )

    files = build_pad_export_files([pad])
    archive_paths = [path for path, _ in files]

    assert all(not path.startswith("/") for path in archive_paths)
    assert all(".." not in path.split("/") for path in archive_paths)
    assert any(path.startswith("outside/notes/") for path in archive_paths)


def test_full_export_includes_trash_user_and_extracted_attachments():
    png = b"\x89PNG\r\n\x1a\nfake"
    data_uri = "data:image/png;base64," + base64.b64encode(png).decode()
    pads = [
        _pad(
            id="c1111111-0000-0000-0000-000000000001",
            name="Notes",
            pad_type="document",
            data={
                "content": "# Notes",
                "attachments": [
                    {"id": "1", "name": "pic.png", "url": data_uri},
                    {"id": "2", "name": "remote.pdf", "url": "https://example.org/a.pdf"},
                ],
            },
        ),
        _pad(
            id="c2222222-0000-0000-0000-000000000002",
            name="Old",
            pad_type="document",
            data={"content": "gone but owned"},
            deleted_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        ),
    ]

    archive = build_export_zip(pads, user=_user())
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        names = zf.namelist()
        assert "trash/Old--c2222222-0000-0000-0000-000000000002.md" in names
        attachment_path = "attachments/c1111111-0000-0000-0000-000000000001/pic.png"
        assert zf.read(attachment_path) == png
        manifest = json.loads(zf.read("manifest.json"))
        user_export = json.loads(zf.read("user.json"))

    assert manifest["counts"] == {"pads": 2, "trashed_pads": 1, "attachments": 2}
    assert manifest["user"] == {
        "id": "u1111111-0000-0000-0000-000000000001",
        "username": "demo",
    }
    external = next(a for a in manifest["attachments"] if a["name"] == "remote.pdf")
    assert external["url"] == "https://example.org/a.pdf"
    assert "file" not in external

    assert user_export["schema"] == "alcove.user-export/v1"
    assert user_export["user"]["folders"] == [{"name": "Work"}]
    # No secrets or privilege data in the export.
    assert "roles" not in user_export["user"]
    assert b"someone-else" not in archive
