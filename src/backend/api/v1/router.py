"""Versioned HTTP boundary for external and browser clients."""

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from application.api_tokens import ApiTokenError, ApiTokenService
from services.key_budgets import BudgetExceeded, usage_snapshot
from application.errors import (
    ApplicationError,
    PermissionDeniedError,
    PreconditionRequiredError,
    ResourceNotFoundError,
    ValidationError,
)
from application.capture import CaptureService
from application.comments import CommentService
from application.membership import MembershipService
from application.obsidian_sync import ObsidianSyncService
from application.pad_batch import MAX_BATCH_ITEMS, batch_pads as run_batch_pads
from application.pad_writes import PadWriteService
from application.pads import PadQueryService, pad_content, pad_summary
from application.folder_ops import delete_folder as run_delete_folder
from application.folder_ops import rename_folder as run_rename_folder
from application.workspaces import resolve_bound_scope
from application.principal import Principal, principal_from_session
from database.database import get_session
from dependencies import require_auth

from .schemas import (
    ApiTokenApprovalRequest,
    ApiTokenBudgetsRequest,
    ApiTokenDelegateRequest,
    ApiTokenDelegationRequest,
    ApiTokenCreateRequest,
    ApiTokenCreatedResponse,
    ApiTokenResponse,
    BatchPadsRequest,
    CaptureDestination,
    CaptureRequest,
    CaptureResponse,
    CreatePadRequest,
    FolderDeleteRequest,
    FolderRenameRequest,
    GuestCommentCreateRequest,
    PadContentResponse,
    PadArchiveRequest,
    PadDataUpdateRequest,
    PadRestoreVersionRequest,
    PadVersionSummary,
    MemberByIdentityRequest,
    ObsidianSyncManifest,
    ObsidianSyncPullResponse,
    ObsidianSyncPushRequest,
    ObsidianSyncPushResponse,
    MyRoleResponse,
    PadMemberRequest,
    PadMemberResponse,
    PadMetadataUpdateRequest,
    PadReadResponse,
    PadSummary,
    SearchResult,
    ExactSearchRequest,
    ExactSearchResponse,
    ShareLinkCreatedResponse,
    ShareLinkRequest,
    ShareLinkResolveResponse,
    ShareLinkResponse,
    SharingPolicyRequest,
    UserMeResponse,
)


v1_router = APIRouter(prefix="/api/v1", tags=["v1"])


def get_pad_query_service(session: AsyncSession = Depends(get_session)) -> PadQueryService:
    return PadQueryService(session)


def get_pad_write_service(session: AsyncSession = Depends(get_session)) -> PadWriteService:
    return PadWriteService(session)


def get_membership_service(session: AsyncSession = Depends(get_session)) -> MembershipService:
    return MembershipService(session)


def get_capture_service(session: AsyncSession = Depends(get_session)) -> CaptureService:
    return CaptureService(PadWriteService(session))


def get_obsidian_sync_service(
    session: AsyncSession = Depends(get_session),
) -> ObsidianSyncService:
    return ObsidianSyncService(session)


async def require_v1_auth(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> Principal:
    """Authenticate a browser session or an explicit v1 Bearer API token."""
    authorization = request.headers.get("Authorization", "")
    if authorization:
        scheme, _, credentials = authorization.partition(" ")
        if scheme.lower() != "bearer" or not credentials.strip():
            raise HTTPException(
                status_code=401,
                detail={"code": "unauthenticated", "message": "Invalid Authorization header"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        # #262: charge hints from the request shape. A non-GET v1
        # call is a write; POST /pads creates a pad. Capture counts
        # as a write only (it may append instead of creating).
        writes = 0 if request.method in ("GET", "HEAD", "OPTIONS") else 1
        if request.method == "POST" and request.url.path.rstrip("/") == "/api/v1/search/exact":
            writes = 0
        pads = 1 if request.method == "POST" and request.url.path.rstrip("/") == "/api/v1/pads" else 0
        # #459: a batch call is N writes, not one -- peek the already
        # Starlette-cached body for the item count (never re-reads the
        # stream; the route's own body-model parse reuses it). An
        # unreadable/malformed body charges 1 and lets validation
        # answer the 422, same as every other route.
        if request.method == "POST" and request.url.path.rstrip("/") == "/api/v1/pads/batch":
            try:
                body = await request.json()
                writes = max(1, min(MAX_BATCH_ITEMS, len(body.get("operations") or [])))
            except Exception:
                writes = 1
        try:
            # #261: journal the route template (never the raw path,
            # which can embed ids) as the token action name.
            route_obj = request.scope.get("route")
            route_label = f"{request.method} {route_obj.path}" if route_obj is not None else request.method
            principal = await ApiTokenService(session).authenticate(
                credentials.strip(), writes=writes, pads=pads, route=route_label)
        except BudgetExceeded as exceeded:
            raise HTTPException(
                status_code=429,
                detail={
                    **exceeded.as_dict(),
                    "message": (
                        "Daily budget reached for this API token "
                        f"({exceeded.budget}: {exceeded.used}/{exceeded.limit}). "
                        "Raise the ceiling in Alcove Settings > API tokens."
                    ),
                },
                headers={"Retry-After": str(exceeded.retry_after)},
            ) from exceeded
        if principal is None:
            raise HTTPException(
                status_code=401,
                detail={"code": "unauthenticated", "message": "Invalid or expired API token"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        return principal

    try:
        user = await require_auth(request)
    except HTTPException as error:
        code = "forbidden" if error.status_code == 403 else "unauthenticated"
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": code, "message": error.detail},
            headers=error.headers,
        ) from error
    return principal_from_session(user)


def require_v1_scope(scope: str) -> Callable[..., Any]:
    async def dependency(principal: Principal = Depends(require_v1_auth)) -> Principal:
        # Preserve compatibility with existing tests/internal overrides that
        # still return a UserSession-shaped object.
        has_scope = getattr(principal, "has_scope", lambda _: True)
        if not has_scope(scope):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "insufficient_scope",
                    "message": f"Scope '{scope}' is required",
                    "required_scope": scope,
                },
                headers={"WWW-Authenticate": f'Bearer scope="{scope}"'},
            )
        return principal
    return dependency


async def require_v1_browser_session(
    principal: Principal = Depends(require_v1_auth),
) -> Principal:
    if not getattr(principal, "is_session", False):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "session_required",
                "message": "This operation requires an interactive browser session",
            },
        )
    return principal


def _http_error(error: ApplicationError) -> HTTPException:
    detail = {"code": error.code, "message": error.message}
    if error.details:
        detail["details"] = error.details
    return HTTPException(status_code=error.status_code, detail=detail)


def _etag(value: datetime | None) -> str:
    return f'"{value.isoformat()}"' if value else '"missing"'


def _if_match(value: str | None) -> datetime:
    if not value:
        raise _http_error(PreconditionRequiredError("If-Match is required for pad writes"))
    raw = value.strip()
    # Proxies (nginx/Cloudflare) may weaken our strong ETag to W/"...";
    # accept it back verbatim as If-Match (prod proof 2026-12-28).
    if raw.startswith("W/"):
        raw = raw[2:].strip()
    if raw == "*":
        raise _http_error(ValidationError("If-Match '*' is not accepted for pad writes"))
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        raw = raw[1:-1]
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as error:
        raise _http_error(ValidationError("If-Match must contain a valid pad timestamp")) from error


def _member_response(member: Any) -> dict[str, Any]:
    if isinstance(member, dict):
        return member
    return {
        "id": member.id,
        "pad_id": getattr(member, "pad_id", None),
        "folder": getattr(member, "folder", None),
        "user_id": member.user_id,
        "role": member.role,
        "source": "folder" if getattr(member, "folder", None) else "pad",
        "expires_at": getattr(member, "expires_at", None),
        "created_at": member.created_at,
    }


def _share_link_response(link: Any, token: str | None = None) -> dict[str, Any]:
    payload = {
        "id": link.id,
        "pad_id": link.pad_id,
        "folder": link.folder,
        "role": link.role,
        "expires_at": link.expires_at,
        "revoked_at": link.revoked_at,
        "created_at": link.created_at,
    }
    if token is not None:
        payload["token"] = token
    return payload


def _token_response(token: Any) -> dict[str, Any]:
    return {
        "id": token.id,
        "name": token.name,
        "token_prefix": token.token_prefix,
        "scopes": list(token.scopes or []),
        "created_at": token.created_at,
        "expires_at": token.expires_at,
        "revoked_at": token.revoked_at,
        "last_used_at": token.last_used_at,
        "workspace_id": getattr(token, "workspace_id", None),
        "require_approval": bool(getattr(token, "require_approval", False)),
        "allow_delegation": bool(getattr(token, "allow_delegation", False)),
        "delegation_depth": int(getattr(token, "delegation_depth", 0) or 0),
        "delegated_from_id": getattr(token, "delegated_from_id", None),
        **{
            ("budget_resets_at" if key == "resets_at" else key): (datetime.fromisoformat(value) if key == "resets_at" else value)
            for key, value in usage_snapshot(token).items()
        },
    }



async def _maybe_propose(user: Principal, session: AsyncSession,
                         operation: str, arguments: dict,
                         pad_id: UUID | None = None):
    """#260: approval-mode API tokens propose instead of writing.

    Returns a 202 JSONResponse when the write was queued for human
    approval, None when it may execute immediately (browser session
    or a token without proposal mode: the historical behaviour).
    """
    if not (getattr(user, "is_api_token", False)
            and getattr(user, "require_approval", False)):
        return None
    from application.agent_approvals import ProposalError, create_proposal
    from database.models import PadStore
    from sqlalchemy import select as _select

    pad_name = None
    if pad_id is not None:
        pad_name = (await session.execute(
            _select(PadStore.display_name).where(PadStore.id == pad_id)
        )).scalar_one_or_none()
    try:
        row, created = await create_proposal(
            session,
            owner_id=user.id,
            source="api_token",
            credential_id=user.token_id,
            credential_name=getattr(user, "token_name", "") or "API token",
            operation=operation,
            arguments=arguments,
            workspace_id=getattr(user, "workspace_id", None),
            scopes=sorted(getattr(user, "scopes", []) or []),
            pad_name=pad_name,
        )
    except ProposalError as error:
        raise HTTPException(
            status_code=429,
            detail={"code": error.code, "message": str(error)}) from None
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "status": "pending_approval",
            "proposal_id": str(row.id),
            "operation": operation,
            "already_pending": not created,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
            "message": ("Nothing was written: this token requires human "
                        "approval in Alcove Settings > Agent approvals."),
        },
    )


async def _workspace_scope(
    service: PadQueryService, user: Principal, workspace_id: UUID | None
) -> UUID | None:
    """#62 strict scope for read endpoints.

    A workspace-bound token is confined to its single home whatever
    ``?workspace_id=`` says (a different id is the indistinguishable
    404). Unbound callers: absent = global view, present but not a
    workspace the caller belongs to = 404.
    """
    bound = getattr(user, "workspace_id", None)
    if workspace_id is None and bound is None:
        return None
    try:
        return await resolve_bound_scope(
            service.session, user.id, workspace_id, bound
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get("/me", response_model=UserMeResponse)
async def get_me(
    user: Principal = Depends(require_v1_scope("me:read")),
    service: PadQueryService = Depends(get_pad_query_service),
    workspace_id: UUID | None = Query(default=None),
):
    scope = await _workspace_scope(service, user, workspace_id)
    try:
        return await service.get_me(user.id, user, scope)
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get("/browsing-index")
async def browsing_index(
    response: Response,
    user: Principal = Depends(require_v1_scope("pads:read")),
    service: PadQueryService = Depends(get_pad_query_service),
):
    from application.browsing import export_terms

    scope = await _workspace_scope(service, user, None)
    response.headers["Cache-Control"] = "private, no-store"
    return await export_terms(service.session, user.id, scope)


@v1_router.get("/pads", response_model=list[PadSummary])
async def list_pads(
    user: Principal = Depends(require_v1_scope("pads:read")),
    service: PadQueryService = Depends(get_pad_query_service),
    workspace_id: UUID | None = Query(default=None),
):
    scope = await _workspace_scope(service, user, workspace_id)
    return await service.list_pads(user.id, scope)


@v1_router.post("/pads", response_model=PadSummary, status_code=status.HTTP_201_CREATED)
async def create_pad(
    body: CreatePadRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: Principal = Depends(require_v1_scope("pads:write")),
    service: PadWriteService = Depends(get_pad_write_service),
):
    proposal = await _maybe_propose(user, getattr(service, "session", None), "create_pad", {
        "display_name": body.display_name, "pad_type": body.pad_type,
        "content": body.content, "data": body.data,
        "workspace_id": str(body.workspace_id) if body.workspace_id else None,
        "idempotency_key": idempotency_key,
    })
    if proposal is not None:
        return proposal
    try:
        result, replayed = await service.create_pad(
            user,
            display_name=body.display_name,
            pad_type=body.pad_type,
            content=body.content,
            data=body.data,
            idempotency_key=idempotency_key,
            workspace_id=body.workspace_id,
        )
        response.status_code = status.HTTP_200_OK if replayed else status.HTTP_201_CREATED
        response.headers["ETag"] = _etag(datetime.fromisoformat(result["updated_at"].replace("Z", "+00:00")))
        return result
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get("/pads/{pad_id}", response_model=PadReadResponse)
async def read_pad(
    pad_id: UUID,
    response: Response,
    user: Principal = Depends(require_v1_scope("pads:read")),
    service: PadQueryService = Depends(get_pad_query_service),
):
    try:
        pad, data = await service.get_pad_content(pad_id, user.id, getattr(user, "workspace_id", None))
        response.headers["ETag"] = _etag(pad.updated_at)
        return {
            "pad": pad_summary(pad),
            "content": {
                "pad_id": str(pad.id),
                "pad_type": pad.pad_type,
                "updated_at": data.get("updated_at"),
                "data": data,
            },
        }
    except ApplicationError as error:
        if isinstance(error, PermissionDeniedError):
            # A caller must not be able to distinguish a private pad from a
            # nonexistent one through the versioned read surface.
            raise _http_error(ResourceNotFoundError("Pad not found")) from error
        raise _http_error(error) from error


@v1_router.get("/pads/{pad_id}/content", response_model=PadContentResponse)
async def read_pad_content(
    pad_id: UUID,
    response: Response,
    user: Principal = Depends(require_v1_scope("pads:read")),
    service: PadQueryService = Depends(get_pad_query_service),
):
    try:
        pad, data = await service.get_pad_content(pad_id, user.id, getattr(user, "workspace_id", None))
        response.headers["ETag"] = _etag(pad.updated_at)
        return {
            "pad_id": str(pad.id),
            "pad_type": pad.pad_type,
            "updated_at": data.get("updated_at"),
            "data": data,
        }
    except ApplicationError as error:
        if isinstance(error, PermissionDeniedError):
            raise _http_error(ResourceNotFoundError("Pad not found")) from error
        raise _http_error(error) from error


@v1_router.put("/pads/{pad_id}/content")
async def update_pad_content(
    pad_id: UUID,
    body: PadDataUpdateRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: Principal = Depends(require_v1_scope("pads:write")),
    service: PadWriteService = Depends(get_pad_write_service),
):
    expected = _if_match(if_match)
    proposal = await _maybe_propose(user, getattr(service, "session", None), "update_pad_content", {
        "pad_id": str(pad_id), "data": body.data, "reason": body.reason,
        "expected_updated_at": expected.isoformat() if expected else None,
        "idempotency_key": idempotency_key,
    }, pad_id=pad_id)
    if proposal is not None:
        return proposal
    try:
        payload, _ = await service.update_data(
            user, pad_id, body.data, expected, idempotency_key,
            version_reason="api_replace_content", reason_detail=body.reason,
        )
        return JSONResponse(
            content=jsonable_encoder(payload),
            headers={"ETag": _etag(datetime.fromisoformat(payload["updated_at"].replace("Z", "+00:00")))},
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.patch("/pads/{pad_id}")
async def update_pad_metadata(
    pad_id: UUID,
    body: PadMetadataUpdateRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: Principal = Depends(require_v1_scope("pads:write")),
    service: PadWriteService = Depends(get_pad_write_service),
):
    expected = _if_match(if_match)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("workspace_id") is not None:
        changes["workspace_id"] = str(changes["workspace_id"])
    proposal = await _maybe_propose(user, getattr(service, "session", None), "update_pad_metadata", {
        "pad_id": str(pad_id), "changes": changes,
        "expected_updated_at": expected.isoformat() if expected else None,
        "idempotency_key": idempotency_key,
    }, pad_id=pad_id)
    if proposal is not None:
        return proposal
    try:
        payload, _ = await service.update_metadata(
            user, pad_id, body.model_dump(exclude_unset=True), expected, idempotency_key
        )
        return JSONResponse(
            content=jsonable_encoder(payload),
            headers={"ETag": _etag(datetime.fromisoformat(payload["updated_at"].replace("Z", "+00:00")))},
        )
    except ApplicationError as error:
        raise _http_error(error) from error



@v1_router.post("/pads/{pad_id}/archive")
async def archive_pad(
    pad_id: UUID,
    body: PadArchiveRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: Principal = Depends(require_v1_scope("pads:write")),
    service: PadWriteService = Depends(get_pad_write_service),
):
    """Archive (tombstone to trash) a pad the caller owns.

    Recoverable, history intact, never a purge: permanent deletion
    stays a signed-in-owner action in Alcove. Requires If-Match.
    """
    expected = _if_match(if_match)
    proposal = await _maybe_propose(user, getattr(service, "session", None), "archive_pad", {
        "pad_id": str(pad_id), "reason": body.reason,
        "expected_updated_at": expected.isoformat() if expected else None,
        "idempotency_key": idempotency_key,
    }, pad_id=pad_id)
    if proposal is not None:
        return proposal
    try:
        payload, _ = await service.archive_pad(
            user, pad_id, expected, reason_detail=body.reason,
            idempotency_key=idempotency_key)
        return payload
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.post("/pads/{pad_id}/restore-archive")
async def restore_archived_pad(
    pad_id: UUID,
    body: PadArchiveRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: Principal = Depends(require_v1_scope("pads:write")),
    service: PadWriteService = Depends(get_pad_write_service),
):
    proposal = await _maybe_propose(user, getattr(service, "session", None), "restore_archive", {
        "pad_id": str(pad_id), "idempotency_key": idempotency_key,
    }, pad_id=pad_id)
    if proposal is not None:
        return proposal
    try:
        payload, _ = await service.restore_archived_pad(
            user, pad_id, idempotency_key=idempotency_key)
        return payload
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get("/pads/{pad_id}/versions", response_model=list[PadVersionSummary])
async def list_pad_versions(
    pad_id: UUID,
    user: Principal = Depends(require_v1_scope("pads:read")),
    service: PadWriteService = Depends(get_pad_write_service),
):
    """Immutable history metadata; owner/admin only (old versions may
    hold pre-de-identification content)."""
    try:
        return await service.list_pad_versions(user, pad_id)
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get("/pads/{pad_id}/versions/{version_id}")
async def read_pad_version(
    pad_id: UUID,
    version_id: UUID,
    user: Principal = Depends(require_v1_scope("pads:read")),
    service: PadWriteService = Depends(get_pad_write_service),
):
    try:
        version = await service.get_pad_version(user, pad_id, version_id)
        return version.to_full_dict()
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.post("/pads/{pad_id}/versions/{version_id}/restore")
async def restore_pad_version(
    pad_id: UUID,
    version_id: UUID,
    body: PadRestoreVersionRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: Principal = Depends(require_v1_scope("pads:write")),
    service: PadWriteService = Depends(get_pad_write_service),
):
    """Restore a version; current content is snapshotted first."""
    expected = _if_match(if_match)
    proposal = await _maybe_propose(user, getattr(service, "session", None), "restore_pad_version", {
        "pad_id": str(pad_id), "version_id": str(version_id),
        "reason": body.reason,
        "expected_updated_at": expected.isoformat() if expected else None,
        "idempotency_key": idempotency_key,
    }, pad_id=pad_id)
    if proposal is not None:
        return proposal
    try:
        payload, _ = await service.restore_pad_version(
            user, pad_id, version_id, expected, reason_detail=body.reason,
            idempotency_key=idempotency_key)
        return payload
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.post("/pads/batch")
async def batch_pads_route(
    body: BatchPadsRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: Principal = Depends(require_v1_scope("pads:write")),
    service: PadWriteService = Depends(get_pad_write_service),
):
    """Up to 100 independent pad writes in one call (#459).

    Each item (replace/archive/rename/organize) commits or is refused
    on its own: a conflict or a refused item never undoes another
    item's write, and the call is never silently all-or-nothing.
    """
    operations = [op.model_dump(exclude_unset=True, mode="json") for op in body.operations]
    proposal = await _maybe_propose(user, getattr(service, "session", None), "batch_pads", {
        "operations": operations, "reason": body.reason,
        "idempotency_key": idempotency_key,
    })
    if proposal is not None:
        return proposal
    try:
        return await run_batch_pads(
            service.session, user, operations,
            reason=body.reason, idempotency_key=idempotency_key, source="api")
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get("/pads/{pad_id}/members", response_model=list[PadMemberResponse])
async def list_members(
    pad_id: UUID,
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    try:
        return [_member_response(member) for member in await service.list_members(user, pad_id)]
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.put("/pads/{pad_id}/members/{user_id}", response_model=PadMemberResponse)
async def upsert_member(
    pad_id: UUID,
    user_id: UUID,
    body: PadMemberRequest,
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    if body.user_id != user_id:
        raise _http_error(ValidationError("Path user_id and body user_id must match"))
    try:
        return _member_response(
            await service.add_member(user, pad_id, user_id, body.role, body.expires_at)
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.delete("/pads/{pad_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_member(
    pad_id: UUID,
    user_id: UUID,
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    try:
        await service.remove_member(user, pad_id, user_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.put("/pads/{pad_id}/sharing", response_model=PadSummary)
async def update_sharing(
    pad_id: UUID,
    body: SharingPolicyRequest,
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    try:
        return pad_summary(await service.set_policy(user, pad_id, body.policy))
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.post(
    "/pads/{pad_id}/members/by-identity", response_model=PadMemberResponse
)
async def add_member_by_identity(
    pad_id: UUID,
    body: MemberByIdentityRequest,
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    try:
        return _member_response(
            await service.add_member_by_identity(
                user, pad_id, body.identity, body.role, body.expires_at
            )
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get("/pads/{pad_id}/my-role", response_model=MyRoleResponse)
async def my_role(
    pad_id: UUID,
    user: Principal = Depends(require_v1_scope("pads:read")),
    service: MembershipService = Depends(get_membership_service),
):
    try:
        role = await service.my_role(user, pad_id)
        return {"pad_id": pad_id, "role": role.value if role else None}
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.post("/folders/rename")
async def rename_folder_route(
    body: FolderRenameRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: Principal = Depends(require_v1_scope("pads:write")),
    session: AsyncSession = Depends(get_session),
):
    """Rename one of the caller's folders everywhere it is referenced (#461).

    A body, not a path segment: folder names may contain ``/`` and
    spaces. Folders are flat and global to the owner (no hierarchy,
    so no "move"); a workspace-bound token is refused like a
    nonexistent folder, never allowed to reach another workspace's
    pads through a folder name.
    """
    proposal = await _maybe_propose(user, session, "rename_folder", {
        "folder": body.folder, "new_name": body.new_name, "reason": body.reason,
        "idempotency_key": idempotency_key,
    })
    if proposal is not None:
        return proposal
    try:
        result, _replayed = await run_rename_folder(
            session, user, body.folder, body.new_name,
            reason=body.reason, idempotency_key=idempotency_key)
        return result
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.post("/folders/delete")
async def delete_folder_route(
    body: FolderDeleteRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: Principal = Depends(require_v1_scope("pads:write")),
    session: AsyncSession = Depends(get_session),
):
    """Delete one of the caller's folders (#461).

    Pads move to the root (never deleted); the folder's own members
    and share links are revoked, direct per-pad grants are untouched.
    """
    proposal = await _maybe_propose(user, session, "delete_folder", {
        "folder": body.folder, "reason": body.reason,
        "idempotency_key": idempotency_key,
    })
    if proposal is not None:
        return proposal
    try:
        result, _replayed = await run_delete_folder(
            session, user, body.folder,
            reason=body.reason, idempotency_key=idempotency_key)
        return result
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get("/folders/{folder}/members", response_model=list[PadMemberResponse])
async def list_folder_members(
    folder: str,
    owner_id: UUID | None = Query(default=None),
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    # owner_id names another user's folder when the caller is a folder
    # admin on it (#63); omitted means the caller's own folder.
    try:
        return [
            _member_response(member)
            for member in await service.list_folder_members(user, folder, owner_id)
        ]
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.put(
    "/folders/{folder}/members/{user_id}", response_model=PadMemberResponse
)
async def upsert_folder_member(
    folder: str,
    user_id: UUID,
    body: PadMemberRequest,
    owner_id: UUID | None = Query(default=None),
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    if body.user_id != user_id:
        raise _http_error(ValidationError("Path user_id and body user_id must match"))
    try:
        return _member_response(
            await service.add_folder_member(
                user, folder, user_id, body.role, body.expires_at, owner_id
            )
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.post(
    "/folders/{folder}/members/by-identity", response_model=PadMemberResponse
)
async def add_folder_member_by_identity(
    folder: str,
    body: MemberByIdentityRequest,
    owner_id: UUID | None = Query(default=None),
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    try:
        return _member_response(
            await service.add_folder_member_by_identity(
                user, folder, body.identity, body.role, body.expires_at, owner_id
            )
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.delete(
    "/folders/{folder}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_folder_member(
    folder: str,
    user_id: UUID,
    owner_id: UUID | None = Query(default=None),
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    try:
        await service.remove_folder_member(user, folder, user_id, owner_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.post(
    "/pads/{pad_id}/share-links",
    response_model=ShareLinkCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_pad_share_link(
    pad_id: UUID,
    body: ShareLinkRequest,
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    try:
        link, token = await service.create_share_link(
            user, pad_id=pad_id, role=body.role, expires_at=body.expires_at
        )
        return _share_link_response(link, token)
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get("/pads/{pad_id}/share-links", response_model=list[ShareLinkResponse])
async def list_pad_share_links(
    pad_id: UUID,
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    try:
        return [
            _share_link_response(link)
            for link in await service.list_share_links(user, pad_id=pad_id)
        ]
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.post(
    "/folders/{folder}/share-links",
    response_model=ShareLinkCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_folder_share_link(
    folder: str,
    body: ShareLinkRequest,
    owner_id: UUID | None = Query(default=None),
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    try:
        link, token = await service.create_share_link(
            user, folder=folder, role=body.role,
            expires_at=body.expires_at, owner_id=owner_id,
        )
        return _share_link_response(link, token)
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get(
    "/folders/{folder}/share-links", response_model=list[ShareLinkResponse]
)
async def list_folder_share_links(
    folder: str,
    owner_id: UUID | None = Query(default=None),
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    try:
        return [
            _share_link_response(link)
            for link in await service.list_share_links(
                user, folder=folder, owner_id=owner_id
            )
        ]
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.delete("/share-links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_share_link(
    link_id: UUID,
    user: Principal = Depends(require_v1_scope("pads:share")),
    service: MembershipService = Depends(get_membership_service),
):
    try:
        await service.revoke_share_link(user, link_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get("/share-links/resolve", response_model=ShareLinkResolveResponse)
async def resolve_share_link(
    token: str | None = Query(default=None),
    pad_id: UUID | None = Query(default=None),
    x_share_token: str | None = Header(default=None, alias="X-Share-Token"),
    service: MembershipService = Depends(get_membership_service),
    session: AsyncSession = Depends(get_session),
):
    """Guest read access through an expiring share link (issue #63).

    No account or scope: the 256-bit token is the credential. The
    guest page sends it in the ``X-Share-Token`` header so it never
    lands in URLs or access logs; ``?token=`` stays accepted for API
    compatibility. Unknown, expired and revoked tokens are
    indistinguishable (404).
    """
    try:
        resolved = await service.resolve_share_link(x_share_token or token or "", pad_id)
    except ApplicationError as error:
        raise _http_error(error) from error
    pads = resolved["pads"]
    content = None
    if len(pads) == 1:
        from domain.pad import Pad

        # No fresh_store: a folder listing returns summary-only
        # pads (data deferred), so the one pad whose content is
        # shown is fetched whole here.
        domain_pad = await Pad.get_by_id(session, pads[0].id)
        if domain_pad is not None:
            content = {
                "pad_id": str(pads[0].id),
                "pad_type": pads[0].pad_type,
                "updated_at": pads[0].updated_at.isoformat() if pads[0].updated_at else None,
                # Nil viewer id: guests get no one's per-user appState.
                "data": pad_content(domain_pad, UUID(int=0)),
            }
    return {
        "role": resolved["role"],
        "folder": resolved["folder"],
        "pads": [pad_summary(pad) for pad in pads],
        "content": content,
    }


@v1_router.get("/share-links/comments")
async def guest_list_comments(
    pad_id: UUID = Query(...),
    x_share_token: str | None = Header(default=None, alias="X-Share-Token"),
    session: AsyncSession = Depends(get_session),
):
    """Comment threads for a guest link (issue #63): viewer links read,
    commenter links also post (POST below). Token in the
    ``X-Share-Token`` header only; bad tokens and pads outside the
    link answer the same 404 as resolve. No participant list."""
    try:
        return await CommentService(session).guest_list_threads(
            x_share_token or "", pad_id
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.post("/share-links/comments", status_code=status.HTTP_201_CREATED)
async def guest_create_comment(
    body: GuestCommentCreateRequest,
    x_share_token: str | None = Header(default=None, alias="X-Share-Token"),
    session: AsyncSession = Depends(get_session),
):
    """Post a guest comment through a commenter share link (#63).

    No account: the comment carries the typed ``guest_name`` and the
    link id. Viewer links get 403, bad tokens 404 (see resolve)."""
    try:
        return await CommentService(session).guest_create(
            x_share_token or "",
            body.pad_id,
            body=body.body,
            guest_name=body.guest_name,
            parent_id=body.parent_id,
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get("/search", response_model=list[SearchResult])
async def search_pads(
    q: str = Query(min_length=0, max_length=200),
    limit: int = Query(default=50, ge=1, le=100),
    user: Principal = Depends(require_v1_scope("search:read")),
    service: PadQueryService = Depends(get_pad_query_service),
    workspace_id: UUID | None = Query(default=None),
    verification: Literal["verified", "expired", "needs_review"] | None = Query(default=None),
):
    # Read-only filter (#465): an API token may hunt expired pads,
    # it may never verify one (no v1/MCP write route exists).
    scope = await _workspace_scope(service, user, workspace_id)
    return await service.search(
        user.id, q, limit=limit, workspace_id=scope, verification=verification
    )


@v1_router.post("/tokens", response_model=ApiTokenCreatedResponse, status_code=status.HTTP_201_CREATED)
async def create_api_token(
    body: ApiTokenCreateRequest,
    user: Principal = Depends(require_v1_browser_session),
    session: AsyncSession = Depends(get_session),
):
    try:
        token, raw = await ApiTokenService(session).create(
            user, name=body.name, scopes=body.scopes,
            expires_in_days=body.expires_in_days,
            workspace_id=body.workspace_id,
            daily_call_limit=body.daily_call_limit,
            daily_write_limit=body.daily_write_limit,
            daily_pad_limit=body.daily_pad_limit,
            require_approval=body.require_approval,
            allow_delegation=body.allow_delegation,
        )
        return {**_token_response(token), "token": raw}
    except ApiTokenError as error:
        raise HTTPException(
            status_code=422,
            detail={"code": "validation_error", "message": str(error)},
        ) from error


@v1_router.get("/tokens", response_model=list[ApiTokenResponse])
async def list_api_tokens(
    user: Principal = Depends(require_v1_browser_session),
    session: AsyncSession = Depends(get_session),
):
    return [_token_response(token) for token in await ApiTokenService(session).list_for_user(user.id)]


@v1_router.delete("/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_token(
    token_id: UUID,
    user: Principal = Depends(require_v1_browser_session),
    session: AsyncSession = Depends(get_session),
):
    if not await ApiTokenService(session).revoke(user, token_id):
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Token not found"})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@v1_router.patch("/tokens/{token_id}/budgets", response_model=ApiTokenResponse)
async def update_api_token_budgets(
    token_id: UUID,
    body: ApiTokenBudgetsRequest,
    user: Principal = Depends(require_v1_browser_session),
    session: AsyncSession = Depends(get_session),
):
    changes = {field: getattr(body, field) for field in body.model_fields_set}
    try:
        token = await ApiTokenService(session).update_budgets(user, token_id, changes)
    except ApiTokenError as error:
        raise HTTPException(
            status_code=409,
            detail={"code": "conflict", "message": str(error)},
        ) from error
    if token is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Token not found"})
    return _token_response(token)


@v1_router.patch("/tokens/{token_id}/approval", response_model=ApiTokenResponse)
async def update_api_token_approval(
    token_id: UUID,
    body: ApiTokenApprovalRequest,
    user: Principal = Depends(require_v1_browser_session),
    session: AsyncSession = Depends(get_session),
):
    """Toggle proposal mode (#260) on an existing API token."""
    try:
        token = await ApiTokenService(session).update_approval(
            user, token_id, body.require_approval)
    except ApiTokenError as error:
        raise HTTPException(
            status_code=409,
            detail={"code": "conflict", "message": str(error)},
        ) from error
    if token is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Token not found"})
    return _token_response(token)


@v1_router.post(
    "/capture", response_model=CaptureResponse, status_code=status.HTTP_201_CREATED
)
async def capture(
    body: CaptureRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: Principal = Depends(require_v1_scope("capture:write")),
    service: CaptureService = Depends(get_capture_service),
):
    """Zero-friction capture for the extension, bookmarklet page and PWA
    share target. A ``capture:write`` token can create captured pads,
    list destination titles and append clips to a chosen document pad —
    nothing else (no content read, edit, share or delete); a browser
    session works too (the /capture page)."""
    proposal = await _maybe_propose(user, getattr(service.pad_writes, "session", None), "capture", {
        "url": body.url, "text": body.text, "title": body.title,
        "tags": body.tags, "kind": body.kind, "source": body.source, "folder": body.folder,
        "destination_pad_id": str(body.destination_pad_id) if body.destination_pad_id else None,
        "screenshot": body.screenshot,
        "idempotency_key": idempotency_key,
    }, pad_id=body.destination_pad_id)
    if proposal is not None:
        return proposal
    try:
        pad, replayed, fetched = await service.capture(
            user,
            url=body.url,
            text=body.text,
            title=body.title,
            tags=body.tags,
            idempotency_key=idempotency_key,
            destination_pad_id=body.destination_pad_id,
            screenshot=body.screenshot,
            kind=body.kind, source=body.source, folder=body.folder,
        )
    except PermissionDeniedError as error:
        # A destination the caller cannot write must look like a pad that
        # does not exist (same rule as the versioned read surface).
        raise _http_error(ResourceNotFoundError("Pad not found")) from error
    except ApplicationError as error:
        raise _http_error(error) from error
    if not replayed and body.destination_pad_id is None:
        # #501: every new capture lands in the inbox; try once, bounded
        # and governed, for a folder/tags/duplicate/excerpt suggestion.
        # Never blocks or fails the capture itself.
        session = getattr(service.pad_writes, "session", None)
        if session is not None:
            from application.capture_inbox import generate_proposal_for_capture

            await generate_proposal_for_capture(session, user, UUID(pad["id"]))
    if replayed:
        response.status_code = status.HTTP_200_OK
    return {"pad": pad, "fetched": fetched}


@v1_router.get(
    "/capture/destinations", response_model=list[CaptureDestination]
)
async def list_capture_destinations(
    user: Principal = Depends(require_v1_scope("capture:write")),
    service: PadQueryService = Depends(get_pad_query_service),
):
    """Destination picker for the web clipper (#66): document pads the
    caller may append a capture to, titles only, most recent first."""
    return await service.list_capture_destinations(user)


@v1_router.get("/sync/obsidian/manifest", response_model=ObsidianSyncManifest)
async def obsidian_sync_manifest(
    user: Principal = Depends(require_v1_scope("pads:read")),
    service: ObsidianSyncService = Depends(get_obsidian_sync_service),
):
    """Manifest of the caller's own Markdown document pads (#64).

    Each entry carries the vault-relative path hint, the SHA-256 of
    the exact Markdown, the pad version (updated_at) and the embedded
    attachment inventory (metadata only, lot 3). A plugin diffs this
    against its local state to decide what to pull/push; content
    itself is never in the manifest.
    """
    return await service.manifest(user)


@v1_router.get(
    "/sync/obsidian/pads/{pad_id}", response_model=ObsidianSyncPullResponse
)
async def obsidian_sync_pull(
    pad_id: UUID,
    user: Principal = Depends(require_v1_scope("pads:read")),
    service: ObsidianSyncService = Depends(get_obsidian_sync_service),
):
    """Pull one pad's Markdown verbatim (wikilinks preserved)."""
    try:
        return await service.pull(user, pad_id)
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.put(
    "/sync/obsidian/pads/{pad_id}", response_model=ObsidianSyncPushResponse
)
async def obsidian_sync_push(
    pad_id: UUID,
    body: ObsidianSyncPushRequest,
    user: Principal = Depends(require_v1_scope("pads:write")),
    service: ObsidianSyncService = Depends(get_obsidian_sync_service),
):
    """Push edited Markdown with optimistic concurrency (#64).

    ``base_hash`` is the hash the client last synced. If the server
    pad moved on, the answer is ``409 conflict`` with the server
    hash/version in ``detail.details`` and nothing is written; there
    is no force flag. Pushing content the server already holds is a
    no-op success (``changed: false``). Newly introduced data-URI
    attachments that are unsupported, malformed or oversized are
    ``422`` with ``detail.details.attachment_problems`` (lot 3).
    """
    proposal = await _maybe_propose(user, getattr(service, "session", None), "obsidian_push", {
        "pad_id": str(pad_id), "content": body.content,
        "base_hash": body.base_hash,
    }, pad_id=pad_id)
    if proposal is not None:
        return proposal
    try:
        return await service.push(
            user, pad_id, content=body.content, base_hash=body.base_hash
        )
    except ApplicationError as error:
        raise _http_error(error) from error



@v1_router.post(
    "/tokens/{token_id}/delegate",
    response_model=ApiTokenCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def delegate_api_token(
    token_id: UUID,
    body: ApiTokenDelegateRequest,
    user: Principal = Depends(require_v1_auth),
    session: AsyncSession = Depends(get_session),
):
    """Mint a bounded delegate token (#275).

    Callable by the browser-session owner, or by the parent token
    itself (an agent delegating to a sub-agent). A token can only
    ever delegate from itself, inside its own mandate; escalation
    attempts are refused and journaled.
    """
    from sqlalchemy import select

    from application.agent_delegation import DelegationError
    from database.models import ApiTokenStore

    if getattr(user, "is_api_token", False) and user.token_id != token_id:
        raise HTTPException(
            status_code=403,
            detail={"code": "delegation_forbidden",
                    "message": "A token can only delegate from itself"},
        )
    parent = (await session.execute(
        select(ApiTokenStore).where(
            ApiTokenStore.id == token_id,
            ApiTokenStore.user_id == user.id,
        )
    )).scalar_one_or_none()
    if parent is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "not_found", "message": "Token not found"})
    now = datetime.now(timezone.utc)
    if body.expires_in_days is not None:
        expires_at = now + timedelta(days=body.expires_in_days)
    else:
        expires_at = min(now + timedelta(days=30), parent.expires_at)
    limits = {
        field: (getattr(body, field) if field in body.model_fields_set
                else getattr(parent, field, None))
        for field in ("daily_call_limit", "daily_write_limit",
                      "daily_pad_limit")
    }
    try:
        token, raw = await ApiTokenService(session).delegate(
            user, parent,
            name=body.name,
            scopes=body.scopes if body.scopes is not None
            else list(parent.scopes or []),
            expires_at=expires_at,
            require_approval=body.require_approval,
            allow_delegation=body.allow_delegation,
            **limits,
        )
    except DelegationError as error:
        raise HTTPException(
            status_code=422,
            detail={"code": error.code, "message": str(error)},
        ) from error
    return {**_token_response(token), "token": raw}


@v1_router.patch("/tokens/{token_id}/delegation", response_model=ApiTokenResponse)
async def update_api_token_delegation(
    token_id: UUID,
    body: ApiTokenDelegationRequest,
    user: Principal = Depends(require_v1_browser_session),
    session: AsyncSession = Depends(get_session),
):
    """Toggle the delegation opt-in (#275), browser owner only."""
    try:
        token = await ApiTokenService(session).update_delegation(
            user, token_id, body.allow_delegation)
    except ApiTokenError as error:
        raise HTTPException(
            status_code=409,
            detail={"code": "conflict", "message": str(error)},
        ) from error
    if token is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "not_found", "message": "Token not found"})
    return _token_response(token)


@v1_router.post("/search/exact", response_model=ExactSearchResponse)
async def search_exact(
    body: ExactSearchRequest,
    user: Principal = Depends(require_v1_scope("pads:read")),
    session: AsyncSession = Depends(get_session),
):
    from application.exact_search import count_exact_occurrences

    try:
        return await count_exact_occurrences(
            session, user.id, **body.model_dump(), bound_workspace_id=user.workspace_id,
        )
    except ApplicationError as error:
        raise _http_error(error) from error


@v1_router.get(
    "/folders/export.zip", response_class=Response,
    responses={200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}},
)
async def export_folder_zip(
    folder: str = Query(..., min_length=1, max_length=80),
    include_trash: bool = False,
    include_versions: bool = False,
    user: Principal = Depends(require_v1_scope("pads:read")),
    session: AsyncSession = Depends(get_session),
):
    """Export up to 500 owned pads in one folder, without account settings."""
    from pathlib import Path

    from starlette.concurrency import run_in_threadpool
    from starlette.responses import FileResponse

    from application.folder_export import build_folder_export
    from routers.pad_router import _export_gate, _export_tempfile

    if not _export_gate.try_acquire():
        raise HTTPException(429, "Export already in progress", headers={"Retry-After": "60"})
    path = None

    def cleanup():
        try:
            if path:
                Path(path).unlink(missing_ok=True)
        finally:
            _export_gate.release()

    class FolderArchive(FileResponse):
        async def __call__(self, scope, receive, send):
            try:
                await super().__call__(scope, receive, send)
            finally:
                cleanup()

    try:
        fileobj, path = await run_in_threadpool(_export_tempfile)
        with fileobj:
            await build_folder_export(session, user, fileobj, folder=folder,
                                      include_trash=include_trash, include_versions=include_versions)
        return FolderArchive(path, filename="alcove-folder.zip", media_type="application/zip",
                             headers={"Cache-Control": "no-store"})
    except ApplicationError as error:
        cleanup()
        raise _http_error(error) from error
    except BaseException:
        cleanup()
        raise
