import io
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

import application.folder_export as export
from api.v1.router import get_session, require_v1_auth, v1_router
from application.errors import ResourceNotFoundError, ValidationError
from application.pad_exports import ExportArchiveWriter
from application.principal import Principal
from database.models import PadMemberStore, UserStore
from database.models.audit_event_model import AuditEventStore
from database.models.version_model import PadVersion
from test_pad_history_archive import _pad, _user


def test_download_and_cleanup(monkeypatch, tmp_path):
    from routers import pad_router

    path = tmp_path / "folder.zip"
    monkeypatch.setattr(pad_router, "_export_tempfile", lambda: (path.open("wb"), str(path)))

    async def dummy(session, user, fileobj, **options):
        assert options == dict(folder="demo", include_versions=False, include_trash=False)
        writer = ExportArchiveWriter(fileobj)
        writer.finish(scope={"type": "folder", **options})

    monkeypatch.setattr(export, "build_folder_export", dummy)
    app = FastAPI()
    app.include_router(v1_router)
    app.dependency_overrides[require_v1_auth] = lambda: Principal(id=uuid4())
    app.dependency_overrides[get_session] = lambda: None
    response = TestClient(app).get("/api/v1/folders/export.zip?folder=demo")
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert set(archive.namelist()) == {"README.md", "manifest.json"}
    assert not path.exists() and not pad_router._export_gate.held


def test_version_entry_allowlist():
    stream = io.BytesIO()
    writer = ExportArchiveWriter(stream)
    version = SimpleNamespace(id=uuid4(), pad_id=uuid4(), author_id=uuid4(), author_type="session",
                              pad_type="document", created_at=None, reason="dummy", snapshot_reason="auto",
                              data={"content": "old"}, token="never-export")
    writer.add_versions([version])
    writer.finish(scope={"type": "folder", "include_versions": True})
    with ZipFile(stream) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["counts"]["versions"] == 1
        path = manifest["versions"][0]["path"]
        assert path == f"versions/{version.pad_id}/{version.id}.json"
        assert b"never-export" not in archive.read(path)
        assert json.loads(archive.read(path))["data"] == version.data


@pytest.mark.integration
async def test_folder_archive(integration_session, monkeypatch):
    s = integration_session
    owner, other = await _user(s, "export"), await _user(s, "other")
    folder = str(uuid4())
    pad = await _pad(s, owner, "active", "current")
    trash = await _pad(s, owner, "deleted", "trashed content")
    shared = await _pad(s, other, "shared", "foreign")
    for item in (pad, trash, shared):
        item.folder = folder
    trash.deleted_at = datetime.now(timezone.utc)
    s.add(PadMemberStore(pad_id=shared.id, user_id=owner, role="viewer"))
    s.add(PadVersion(pad_id=pad.id, data={"content": "historical"}, author_id=owner))
    (await s.get(UserStore, owner)).folders = ["empty"]
    await s.commit()

    async def build(uid=owner, name=folder, **options):
        stream = io.BytesIO()
        await export.build_folder_export(s, Principal(id=uid), stream, folder=name, **options)
        with ZipFile(stream) as archive:
            files = {path: archive.read(path) for path in archive.namelist()}
        return json.loads(files["manifest.json"]), files

    manifest, files = await build()
    audit = await s.scalar(select(AuditEventStore.event_metadata).where(
        AuditEventStore.actor_user_id == owner, AuditEventStore.action == "folder.exported"))
    assert audit == {**manifest["scope"], "counts": {"pads": 1, "trashed_pads": 0, "versions": 0}}
    assert manifest["scope"] == dict(type="folder", folder=folder, include_trash=False, include_versions=False)
    assert manifest["counts"]["pads"] == 1 and manifest["counts"]["trashed_pads"] == 0
    assert "versions" not in manifest and "user.json" not in files
    assert any(p.endswith(".pad.json") for p in files)
    assert any(p.endswith(".md") and p != "README.md" for p in files)
    for word in (b"foreign", b"historical", b"whitelist", b"token", b"trashed content"):
        assert word not in b"".join(files.values())
    manifest, files = await build(include_trash=True, include_versions=True)
    assert manifest["counts"]["trashed_pads"] == manifest["counts"]["versions"] == 1
    assert any(p.startswith("trash/") for p in files)
    assert b"historical" in files[manifest["versions"][0]["path"]]
    assert (await build(name="empty"))[0]["counts"]["pads"] == 0
    with pytest.raises(ResourceNotFoundError):
        await build(uid=other, name="empty")
    monkeypatch.setattr(export, "MAX_PADS", 1)
    with pytest.raises(ValidationError, match="maximum 1"):
        await build(include_trash=True)
