"""Library health summary (#530): owner-only, bounded, read-only.

Unit tests run without a database (normalisation, compiled SQL owner
filter and LIMITs, auth on the route). Integration tests (real
PostgreSQL, skipped without TEST_DATABASE_URL) check the exact counters
on dummy data and that a stranger sees nothing of another user's pads.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from application import library_health as lh


def test_normalize_name_folds_case_accents_spaces_and_hash():
    assert lh.normalize_name("ICAM") == lh.normalize_name("Icam") == "icam"
    assert lh.normalize_name("  #École   Centrale ") == "ecolecentrale"
    assert lh.normalize_name("Fab Lab") == lh.normalize_name("fablab") == "fablab"
    assert lh.normalize_name("mon tag") == lh.normalize_name("montag")
    assert lh.normalize_name("") == "" and lh.normalize_name(None) == ""


def test_duplicate_tag_groups_detects_case_variants_only():
    groups = lh.duplicate_tag_groups([("ICAM", 3), ("Icam", 1), ("icam", 2), ("solo", 9), ("Café", 1), ("cafe", 4)])
    assert [g["key"] for g in groups] == ["icam", "cafe"]
    assert groups[0]["pad_count"] == 6
    assert [t["tag"] for t in groups[0]["tags"]] == ["ICAM", "icam", "Icam"]


class _Recorder:
    """Fake session capturing compiled statements; returns empty results."""

    def __init__(self):
        self.sql = []

    async def execute(self, stmt):
        self.sql.append(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})))
        from types import SimpleNamespace
        row = SimpleNamespace(pads=0, folders=0, unfiled=0, untagged=0, expired=0)

        class Result:
            def one(self_inner): return row
            def all(self_inner): return []
        return Result()


async def test_every_query_is_owner_scoped_bounded_and_read_only():
    owner = uuid4()
    recorder = _Recorder()
    out = await lh.library_health(recorder, owner)
    assert len(recorder.sql) == 5
    for sql in recorder.sql:
        assert str(owner) in sql and "deleted_at IS NULL" in sql
        assert not sql.lstrip().upper().startswith(("UPDATE", "DELETE", "INSERT"))
    assert all("LIMIT" in sql for sql in recorder.sql[1:])
    assert f"LIMIT {lh.MAX_DISTINCT_TAGS + 1}" in recorder.sql[1]
    assert out["pads"] == 0 and out["duplicate_tags"]["groups"] == []


def test_route_is_registered_and_requires_auth():
    from dependencies import require_auth
    from routers.pad_router import pad_router

    route = next(r for r in pad_router.routes if getattr(r, "path", None) == "/library-health")
    assert route.methods == {"GET"}
    assert require_auth in [d.call for d in route.dependant.dependencies]
    # Declared before "/{pad_id}"-style routes so it is never shadowed.
    paths = [getattr(r, "path", "") for r in pad_router.routes]
    assert paths.index("/library-health") < min(i for i, p in enumerate(paths) if p.startswith("/{pad_id}"))


async def _user(session, label):
    from database.models import UserStore
    uid = uuid4()
    session.add(UserStore(id=uid, username=f"{label}-{uid}", email=f"{uid}@example.test"))
    await session.flush()
    return uid


def _pad(owner, name, **kw):
    from database.models import PadStore
    return PadStore(id=uuid4(), owner_id=owner, display_name=name, data={"content": "x"},
                    pad_type="document", sharing_policy="private", whitelist=[], **kw)


@pytest.mark.integration
async def test_owner_sees_exact_counters_stranger_sees_nothing(integration_session):
    s = integration_session
    owner, stranger = await _user(s, "owner"), await _user(s, "stranger")
    past = datetime.now(timezone.utc) - timedelta(days=2)
    s.add_all([
        _pad(owner, "Dummy A", folder="Projets", tags=["ICAM", "x"]),
        _pad(owner, "dummy  a", folder="Projets", tags=["Icam"]),
        _pad(owner, "Dummy B", folder="Notes", tags=["icam"]),
        _pad(owner, "Orphelin", folder=None, tags=[]),
        _pad(owner, "Orphelin 2", folder="  ", tags=None),
        _pad(owner, "Périmé", folder="Notes", tags=["x"], verified_at=past - timedelta(days=5),
             verification_expires_at=past),
        _pad(owner, "Corbeille", folder="Trash", tags=["gone"], deleted_at=past),
        _pad(stranger, "Dummy A", folder="Secret", tags=["ICAM", "Icam"]),
    ])
    await s.commit()

    mine = await lh.library_health(s, owner)
    assert (mine["pads"], mine["folders"], mine["unfiled"], mine["untagged"]) == (6, 2, 2, 2)
    assert mine["duplicate_tags"]["groups_total"] == 1
    assert {t["tag"] for t in mine["duplicate_tags"]["groups"][0]["tags"]} == {"ICAM", "Icam", "icam"}
    assert [g["count"] for g in mine["duplicate_titles"]["groups"]] == [2]
    assert mine["expired_verifications"]["total"] == 1
    assert mine["expired_verifications"]["items"][0]["title"] == "Périmé"
    assert {f["folder"]: f["count"] for f in mine["top_folders"]["items"]} == {"Projets": 2, "Notes": 2}
    assert "Secret" not in str(mine) and "gone" not in str(mine)

    theirs = await lh.library_health(s, stranger)
    assert theirs["pads"] == 1 and theirs["folders"] == 1
    assert "Projets" not in str(theirs) and "Périmé" not in str(theirs)
    nobody = await lh.library_health(s, uuid4())
    assert (nobody["pads"], nobody["folders"], nobody["unfiled"], nobody["untagged"]) == (0, 0, 0, 0)
    assert nobody["expired_verifications"]["items"] == [] and nobody["top_folders"]["items"] == []


@pytest.mark.integration
async def test_lists_are_capped_at_twenty(integration_session):
    s = integration_session
    owner = await _user(s, "bulk")
    pads = []
    for i in range(25):
        pads.append(_pad(owner, f"Pad {i}", folder=f"F{i}", tags=[f"Tag{i}", f"tag{i}"]))
        pads.append(_pad(owner, f"Same {i}", folder=f"F{i}"))
        pads.append(_pad(owner, f"same {i}", folder=f"F{i}"))
    s.add_all(pads)
    await s.commit()
    out = await lh.library_health(s, owner)
    assert out["pads"] == 75
    assert out["duplicate_tags"]["groups_total"] == 25
    assert len(out["duplicate_tags"]["groups"]) == lh.MAX_ITEMS and out["duplicate_tags"]["truncated"]
    assert len(out["duplicate_titles"]["groups"]) == lh.MAX_ITEMS
    assert len(out["top_folders"]["items"]) == lh.MAX_ITEMS and out["top_folders"]["truncated"]


def test_duplicate_tag_groups_ignore_removed_spaces():
    # QA refusal #530: "Fab Lab" vs "fablab" and "mon tag" vs "montag"
    # were absent from the groups; spaces are ignored, like case/accents.
    groups = lh.duplicate_tag_groups([
        ("Fab Lab", 2), ("fablab", 1),
        ("mon tag", 3), ("montag", 1),
        ("École Centrale", 1), ("ecolecentrale", 2),
        ("solo", 9),
    ])
    by_key = {g["key"]: {t["tag"] for t in g["tags"]} for g in groups}
    assert by_key == {
        "fablab": {"Fab Lab", "fablab"},
        "montag": {"mon tag", "montag"},
        "ecolecentrale": {"École Centrale", "ecolecentrale"},
    }
