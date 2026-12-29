"""Browser-only review queue for agent write proposals (issue #260).

The signed-in owner lists proposals created by their approval-mode
MCP keys / API tokens and approves or rejects them. Approval replays
the stored call exactly once, confined to the credential's original
workspace binding and scopes; rejection/expiry never applies anything.
API tokens themselves cannot reach this router (browser session only,
via require_auth), so an agent can never approve its own write.
"""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from application.agent_approvals import (
    ProposalError,
    approve_proposal,
    list_proposals,
    pending_count,
    reject_proposal,
    serialize,
)
from application.principal import Principal
from database.database import get_session
from database.models.agent_proposal_model import AgentWriteProposalStore
from dependencies import UserSession, require_auth

agent_approvals_router = APIRouter(
    prefix="/api/agent-approvals", tags=["Agent approvals"])


def _private_json(body: dict, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        jsonable_encoder(body), status_code=status_code,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


async def _executor(session: AsyncSession, row: AgentWriteProposalStore) -> dict:
    """Replay one approved proposal through the original write path."""
    args = dict(row.arguments or {})
    if row.source == "mcp":
        from routers.mcp_router import _TOOL_HANDLERS

        handler = _TOOL_HANDLERS.get(row.operation)
        if handler is None:
            raise ValueError(f"unknown MCP tool: {row.operation}")
        return await handler(
            args, row.owner_id, session,
            bound_workspace_id=row.workspace_id)

    # #501: capture_agent credential_id is not an api_tokens row; never
    # attribute the replay via token_id (FK audit_events.api_token_id).
    capture_agent = row.source == "capture_agent"
    principal = Principal(
        id=row.owner_id,
        auth_type="session" if capture_agent else "api_token",
        scopes=frozenset(row.scopes or []),
        token_id=None if capture_agent else row.credential_id,
        workspace_id=row.workspace_id,
        require_approval=True,
        token_name=row.credential_name,
    )
    if row.operation == "create_pad":
        from application.pad_writes import PadWriteService

        result, _replayed = await PadWriteService(session).create_pad(
            principal,
            display_name=args["display_name"],
            pad_type=args.get("pad_type") or "canvas",
            content=args.get("content"),
            data=args.get("data"),
            idempotency_key=args.get("idempotency_key"),
            workspace_id=UUID(args["workspace_id"]) if args.get("workspace_id") else None,
        )
        return result
    if row.operation == "update_pad_content":
        from application.pad_writes import PadWriteService

        payload, _replayed = await PadWriteService(session).update_data(
            principal, UUID(args["pad_id"]), args["data"],
            _parse_dt(args.get("expected_updated_at")),
            args.get("idempotency_key"),
            version_reason="api_replace_content",
            reason_detail=args.get("reason"),
        )
        return payload
    if row.operation in ("archive_pad", "restore_archive", "restore_pad_version"):
        from application.pad_writes import PadWriteService
        service = PadWriteService(session)
        if row.operation == "archive_pad":
            payload, _ = await service.archive_pad(
                principal, UUID(args["pad_id"]),
                _parse_dt(args.get("expected_updated_at")),
                reason_detail=args.get("reason"),
                idempotency_key=args.get("idempotency_key"))
            return payload
        if row.operation == "restore_archive":
            payload, _ = await service.restore_archived_pad(
                principal, UUID(args["pad_id"]),
                idempotency_key=args.get("idempotency_key"))
            return payload
        payload, _ = await service.restore_pad_version(
            principal, UUID(args["pad_id"]), UUID(args["version_id"]),
            _parse_dt(args.get("expected_updated_at")),
            reason_detail=args.get("reason"),
            idempotency_key=args.get("idempotency_key"))
        return payload
    if row.operation == "update_pad_metadata":
        from application.pad_writes import PadWriteService

        changes = dict(args.get("changes") or {})
        if changes.get("workspace_id"):
            changes["workspace_id"] = UUID(changes["workspace_id"])
        payload, _replayed = await PadWriteService(session).update_metadata(
            principal, UUID(args["pad_id"]), changes,
            _parse_dt(args.get("expected_updated_at")),
            args.get("idempotency_key"),
        )
        return payload
    if row.operation == "capture":
        from application.capture import CaptureService
        from application.pad_writes import PadWriteService

        destination_pad_id = (
            UUID(args["destination_pad_id"])
            if args.get("destination_pad_id") else None)
        pad, _replayed, fetched = await CaptureService(
            PadWriteService(session)).capture(
            principal,
            url=args.get("url"), text=args.get("text"),
            title=args.get("title"), tags=args.get("tags"),
            idempotency_key=args.get("idempotency_key"),
            destination_pad_id=destination_pad_id,
            screenshot=args.get("screenshot"), kind=args.get("kind"),
            source=args.get("source"), folder=args.get("folder"),
        )
        if destination_pad_id is None and not _replayed:
            # #501: this approved write is itself a capture landing --
            # file it in the owner's inbox the same way the direct
            # /api/v1/capture path does.
            from application.capture_inbox import generate_proposal_for_capture

            await generate_proposal_for_capture(session, principal, UUID(pad["id"]))
        return {"pad": pad, "fetched": fetched}
    if row.operation == "capture_triage":
        # #501: the capture inbox agent's own proposal. Applies only
        # the folder/tags it suggested (never the duplicate flag, which
        # is informational only); nothing to apply is a valid outcome
        # (the owner's approval still means "reviewed, nothing to do").
        from application.pad_writes import PadWriteService

        changes: dict = {}
        if args.get("folder"):
            changes["folder"] = args["folder"]
        if args.get("tags"):
            changes["tags"] = args["tags"]
        if not changes:
            return {"pad_id": args.get("pad_id"), "applied": False}
        payload, _replayed = await PadWriteService(session).update_metadata(
            principal, UUID(args["pad_id"]), changes,
            _parse_dt(args.get("expected_updated_at")),
            reason_detail="capture_inbox_triage",
        )
        return {**payload, "applied": True}
    if row.operation == "obsidian_push":
        from application.obsidian_sync import ObsidianSyncService

        return await ObsidianSyncService(session).push(
            principal, UUID(args["pad_id"]),
            content=args["content"], base_hash=args["base_hash"])
    if row.operation == "batch_pads":
        from application.pad_batch import batch_pads

        return await batch_pads(
            session, principal, args.get("operations") or [],
            reason=args.get("reason"),
            idempotency_key=args.get("idempotency_key"), source="api")
    if row.operation in ("rename_folder", "delete_folder"):
        from application.folder_ops import delete_folder, rename_folder

        if row.operation == "rename_folder":
            result, _replayed = await rename_folder(
                session, principal, args["folder"], args["new_name"],
                reason=args.get("reason"),
                idempotency_key=args.get("idempotency_key"))
        else:
            result, _replayed = await delete_folder(
                session, principal, args["folder"],
                reason=args.get("reason"),
                idempotency_key=args.get("idempotency_key"))
        return result
    raise ValueError(f"unknown operation: {row.operation}")


def _parse_dt(value):
    if not value:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


@agent_approvals_router.get("")
async def list_agent_approvals(
    status: str | None = Query(default=None),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    rows = await list_proposals(
        session, owner_id=UUID(str(user.id)), status=status)
    return _private_json({
        "proposals": [serialize(row) for row in rows],
        "pending_count": sum(1 for row in rows if row.status == "pending")
        if status in (None, "pending") else await pending_count(
            session, owner_id=UUID(str(user.id))),
    })


@agent_approvals_router.post("/{proposal_id}/approve")
async def approve_agent_proposal(
    proposal_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        row = await approve_proposal(
            session, owner_id=UUID(str(user.id)),
            proposal_id=proposal_id, executor=_executor)
    except ProposalError as error:
        raise HTTPException(
            status_code=404 if error.code == "not_found" else 409,
            detail=str(error)) from None
    return _private_json({"proposal": serialize(row)})


@agent_approvals_router.post("/{proposal_id}/reject")
async def reject_agent_proposal(
    proposal_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    try:
        row = await reject_proposal(
            session, owner_id=UUID(str(user.id)), proposal_id=proposal_id)
    except ProposalError as error:
        raise HTTPException(
            status_code=404 if error.code == "not_found" else 409,
            detail=str(error)) from None
    return _private_json({"proposal": serialize(row)})
