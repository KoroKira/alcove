"""API/MCP-facing folder rename and delete (issue #461).

Folders are flat names carried on pads plus the owner's folder list --
no hierarchy -- so there is no "move" operation: renaming a folder *is*
moving every pad, folder grant and folder share link that points at
it, in one call. The actual mutation reuses
:func:`application.trash_folders.rename_folder` /
:func:`~application.trash_folders.delete_folder` (the same functions
behind the signed-in owner's browser-session endpoint) unchanged; this
module adds the two things an external credential needs that a
browser session does not:

- Idempotency: a retried call with the same key replays the first
  response instead of raising "folder not found" on the second try
  (after a rename, the old name no longer resolves).
- Workspace binding: folders are global to the owner, never scoped to
  one workspace. A credential bound to a single workspace (#62
  strict) must never be able to move pads out of it by way of a
  folder it was never granted -- refused the same way a nonexistent
  folder is, so the two are indistinguishable.
"""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from application.errors import ResourceNotFoundError
from application.idempotency import reserve
from application.principal import Principal
from application.trash_folders import delete_folder as _delete_folder
from application.trash_folders import rename_folder as _rename_folder


def _require_unbound(principal: Principal) -> None:
    if principal.workspace_id is not None:
        raise ResourceNotFoundError("Folder not found")


async def _idempotency(
    session: AsyncSession, principal: Principal, operation: str,
    key: Optional[str], payload: Any,
):
    scope = (
        f"api-token:{principal.token_id}" if principal.token_id is not None
        else "session"
    )
    return await reserve(
        session, principal_id=principal.id, scope=scope,
        operation=operation, key=key, payload=payload,
    )


async def rename_folder(
    session: AsyncSession,
    principal: Principal,
    folder: str,
    new_name: str,
    *,
    reason: Optional[str] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[dict[str, Any], bool]:
    """Rename one of the owner's folders (API/MCP credential)."""
    _require_unbound(principal)
    payload = {"folder": folder, "new_name": new_name}
    record, replay = await _idempotency(
        session, principal, "folder.rename", idempotency_key, payload)
    if replay is not None:
        return replay, True
    response = await _rename_folder(
        session, principal, folder, new_name, commit=False, reason=reason)
    if record:
        record.response = response
    await session.commit()
    return response, False


async def delete_folder(
    session: AsyncSession,
    principal: Principal,
    folder: str,
    *,
    reason: Optional[str] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[dict[str, Any], bool]:
    """Delete one of the owner's folders (API/MCP credential).

    Pads move to the root; the folder's own grants/links are revoked.
    Never deletes a pad.
    """
    _require_unbound(principal)
    payload = {"folder": folder}
    record, replay = await _idempotency(
        session, principal, "folder.delete", idempotency_key, payload)
    if replay is not None:
        return replay, True
    response = await _delete_folder(
        session, principal, folder, commit=False, reason=reason)
    if record:
        record.response = response
    await session.commit()
    return response, False
