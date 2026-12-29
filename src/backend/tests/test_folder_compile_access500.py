"""Folder compiler (#500): access boundary, end to end.

Real PostgreSQL only (``integration_session``, skipped locally without
``TEST_DATABASE_URL`` -- see AGENTS.md; the CI pipeline runs these).
``services/folder_compile.py``'s own determinism/hole/contradiction/cap
proofs are unit-tested without a DB in test_folder_compile500.py; this
file proves the thing a pure function cannot: a stranger or a
not-quite-member never sees a pad they are not entitled to, even
folded into someone else's briefing.
"""
from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select

import application.folder_compile as folder_compile
from application.errors import ResourceNotFoundError, ValidationError
from application.principal import Principal
from database.models import FolderMemberStore, PadMemberStore
from database.models.pad_folder_compilation_model import PadFolderCompilationStore
from test_pad_history_archive import _pad, _user


async def _folder_pad(session, owner, folder, name, content, pad_type="document"):
    pad = await _pad(session, owner, name, content)
    pad.folder = folder
    pad.pad_type = pad_type
    await session.commit()
    await session.refresh(pad)
    return pad


@pytest.mark.integration
async def test_owner_compiles_own_folder_sections_cite_and_plant_a_hole(integration_session):
    s = integration_session
    owner = await _user(s, "compile-owner")
    folder = f"dossier-{uuid4()}"
    await _folder_pad(s, owner, folder, "Cahier des charges",
                      "Le budget prevu pour le projet est de 5000 euros selon le cahier des charges.")
    await _folder_pad(s, owner, folder, "Reunion", "Le planning prevoit un lancement en mars.")

    plan = ["Budget du projet", "Planning", "Section fantome sans aucune source xyzzy"]
    result = await folder_compile.compile_folder(
        s, Principal(id=owner), owner_id=owner, folder=folder, plan=plan,
    )
    assert result["version"] == 1
    titles_ok = {sec["title"] for sec in result["sections"] if sec["status"] == "ok"}
    assert {"Budget du projet", "Planning"} <= titles_ok
    assert "Section fantome sans aucune source xyzzy" in result["holes"]
    for section in result["sections"]:
        for bullet in section["bullets"]:
            assert bullet["citation"]["quote"]  # every affirmation carries a citation

    # A regeneration appends, it never overwrites.
    again = await folder_compile.compile_folder(
        s, Principal(id=owner), owner_id=owner, folder=folder, plan=plan,
    )
    assert again["version"] == 2
    rows = (await s.execute(select(PadFolderCompilationStore).where(
        PadFolderCompilationStore.owner_id == owner, PadFolderCompilationStore.folder == folder,
    ))).scalars().all()
    assert len(rows) == 2


@pytest.mark.integration
async def test_stranger_gets_not_found_never_a_leak(integration_session):
    s = integration_session
    owner = await _user(s, "compile-owner2")
    stranger = await _user(s, "compile-stranger")
    folder = f"dossier-{uuid4()}"
    await _folder_pad(s, owner, folder, "Secret", "Contenu prive que le stranger ne doit jamais voir.")

    with pytest.raises(ResourceNotFoundError):
        await folder_compile.compile_folder(
            s, Principal(id=stranger), owner_id=owner, folder=folder, plan=["Budget"],
        )
    with pytest.raises(ResourceNotFoundError):
        await folder_compile.get_compilation(
            s, Principal(id=stranger), owner_id=owner, folder=folder,
        )
    # A folder that truly does not exist raises the exact same error --
    # a stranger cannot distinguish "yours, forbidden" from "no such folder".
    with pytest.raises(ResourceNotFoundError):
        await folder_compile.compile_folder(
            s, Principal(id=stranger), owner_id=owner, folder=f"never-{uuid4()}", plan=["Budget"],
        )


@pytest.mark.integration
async def test_folder_member_can_compile_but_sees_only_readable_pads(integration_session):
    s = integration_session
    owner = await _user(s, "compile-owner3")
    member = await _user(s, "compile-member")
    folder = f"dossier-{uuid4()}"
    visible = await _folder_pad(s, owner, folder, "Visible",
                                "Le budget du projet est de 7000 euros pour ce dossier partage.")
    other_folder = f"autre-{uuid4()}"
    await _folder_pad(s, owner, other_folder, "Autre dossier",
                      "Le budget du projet est de 99999 euros mais dans un autre dossier.")
    s.add(FolderMemberStore(owner_id=owner, folder=folder, user_id=member, role="viewer"))
    await s.commit()

    result = await folder_compile.compile_folder(
        s, Principal(id=member), owner_id=owner, folder=folder, plan=["Budget du projet"],
    )
    cited_pad_ids = {
        bullet["citation"]["pad_id"]
        for section in result["sections"] for bullet in section["bullets"]
    }
    assert cited_pad_ids == {str(visible.id)}
    assert "99999" not in str(result["sections"])

    # The same member has no grant on `other_folder`: zero access, not found.
    with pytest.raises(ResourceNotFoundError):
        await folder_compile.compile_folder(
            s, Principal(id=member), owner_id=owner, folder=other_folder, plan=["Budget du projet"],
        )


@pytest.mark.integration
async def test_pad_level_member_sees_only_that_pad_not_the_whole_folder(integration_session):
    """A direct per-pad grant is narrower than a folder grant: the
    folder as a whole is still readable (one pad qualifies), but the
    pad the caller was never granted must never surface in the
    compiled briefing."""
    s = integration_session
    owner = await _user(s, "compile-owner4")
    partial = await _user(s, "compile-partial-member")
    folder = f"dossier-{uuid4()}"
    granted = await _folder_pad(s, owner, folder, "Granted",
                                "Le planning du projet prevoit un jalon en avril.")
    not_granted = await _folder_pad(s, owner, folder, "NotGranted",
                                    "Le planning du projet prevoit secretement un jalon en mai.")
    s.add(PadMemberStore(pad_id=granted.id, user_id=partial, role="viewer"))
    await s.commit()

    result = await folder_compile.compile_folder(
        s, Principal(id=partial), owner_id=owner, folder=folder, plan=["Planning du projet"],
    )
    cited_pad_ids = {
        bullet["citation"]["pad_id"]
        for section in result["sections"] for bullet in section["bullets"]
    }
    assert cited_pad_ids == {str(granted.id)}
    assert "mai" not in str(result["sections"])
    assert str(not_granted.id) not in cited_pad_ids


@pytest.mark.integration
async def test_non_document_pads_are_excluded_from_compilation(integration_session):
    s = integration_session
    owner = await _user(s, "compile-owner5")
    folder = f"dossier-{uuid4()}"
    await _folder_pad(s, owner, folder, "Doc", "Le budget du projet est de 3000 euros.")
    await _folder_pad(s, owner, folder, "Canvas", "Le budget du projet est de 1 euro.", pad_type="canvas")

    result = await folder_compile.compile_folder(
        s, Principal(id=owner), owner_id=owner, folder=folder, plan=["Budget du projet"],
    )
    assert result["pads_considered"] == 1


@pytest.mark.integration
async def test_plan_validation_rejects_empty_plan(integration_session):
    s = integration_session
    owner = await _user(s, "compile-owner6")
    folder = f"dossier-{uuid4()}"
    await _folder_pad(s, owner, folder, "Doc", "Contenu quelconque pour ce dossier de test.")
    with pytest.raises(ValidationError):
        await folder_compile.compile_folder(
            s, Principal(id=owner), owner_id=owner, folder=folder, plan=["   ", ""],
        )


@pytest.mark.integration
async def test_get_compilation_version_not_found(integration_session):
    s = integration_session
    owner = await _user(s, "compile-owner7")
    folder = f"dossier-{uuid4()}"
    await _folder_pad(s, owner, folder, "Doc", "Contenu quelconque pour ce dossier de test.")
    await folder_compile.compile_folder(
        s, Principal(id=owner), owner_id=owner, folder=folder, plan=["Section"],
    )
    with pytest.raises(ResourceNotFoundError):
        await folder_compile.get_compilation_version(
            s, Principal(id=owner), owner_id=owner, folder=folder, version=99,
        )
