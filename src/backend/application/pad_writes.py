"""Controlled pad write use cases for legacy and versioned APIs."""

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from application.audit import record_audit
from application.authorization import PadAction, authorize
from application.errors import (
    ConflictError,
    PermissionDeniedError,
    PreconditionRequiredError,
    ResourceNotFoundError,
    ValidationError,
)
from application.membership import MembershipService
from application.notifications import notify, publish
from application.principal import Principal
from database.models import IdempotencyRecordStore, PadStore
from database.models.version_model import PadVersion
from database.pad_serialization import serialize_pad
from domain.pad_schema import (
    PadDataValidationError,
    enforce_pad_data,
    stamp_schema_version,
)
from services.i18n import kanban_column_titles, normalize_locale
from services.webhooks import pad_snapshot, schedule_pad_event

logger = logging.getLogger(__name__)

VALID_PAD_TYPES = {"canvas", "document", "kanban", "gantt", "latex", "database", "sync_block"}
MAX_DATA_BYTES = 2_000_000




def _check_size(data: Any) -> None:
    if len(json.dumps(data, ensure_ascii=False).encode("utf-8")) > MAX_DATA_BYTES:
        raise ValidationError("Pad data exceeds the 2 MB API limit")


def _enforce_schema(
    pad_type: Optional[str],
    data: Any,
    *,
    pad_id: Any = None,
    existing: Any = None,
    source: str = "write",
) -> None:
    """Strict pad-content validation (#27) as a 422 ValidationError.

    New shape deviations reject; deviations already present in the
    stored payload (``existing``) are tolerated and logged, so legacy
    pads stay editable. Unknown keys always pass through untouched.
    """
    try:
        enforce_pad_data(
            pad_type, data, pad_id=pad_id, existing=existing, source=source
        )
    except PadDataValidationError as error:
        raise ValidationError(
            str(error),
            details={"issues": [i.as_dict() for i in error.issues]},
        ) from error


def initial_canvas_data(owner_id: UUID, data: Optional[dict] = None) -> dict:
    """Canonical stored scene for a brand-new canvas pad.

    No ``data`` = truly blank: ``elements: []``, ``files: {}`` and a
    minimal per-user ``appState``. Explicit ``data`` (a template scene
    sent at creation) is normalised to the same stored shape: missing
    keys default empty, and a plain Excalidraw ``appState`` is wrapped
    under the owner's id (the stored per-user shape every reader
    expects), while an already per-user appState is kept as-is.
    """
    import copy

    source = data if isinstance(data, dict) else {}
    app_state = source.get("appState")
    if not isinstance(app_state, dict):
        app_state = {}
    if str(owner_id) not in app_state:
        app_state = {str(owner_id): app_state}
    return {
        "elements": copy.deepcopy(source.get("elements") or []),
        "files": copy.deepcopy(source.get("files") or {}),
        "appState": copy.deepcopy(app_state),
    }


def _initial_data(
    owner_id: UUID,
    pad_type: str,
    content: Optional[str],
    locale: Optional[str] = None,
) -> dict:
    """Starter content for a new pad; column titles follow ``locale``
    (French by default, so API/MCP callers that pass nothing keep the
    historical wording). Shapes are unchanged per pad type — notably
    the database shape here stays empty, unlike the legacy route's
    seeded columns."""
    if pad_type == "document":
        return {"content": content or "", "format": "markdown"}
    if pad_type == "sync_block":
        return {
            "content": content or "",
            "format": "markdown",
            "sync_block": {"version": 1},
        }
    if pad_type == "kanban":
        todo, doing, done = kanban_column_titles(locale)
        return {"columns": [
            {"id": "col-1", "title": todo, "cards": []},
            {"id": "col-2", "title": doing, "cards": []},
            {"id": "col-3", "title": done, "cards": []},
        ]}
    if pad_type == "gantt":
        return {"tasks": []}
    if pad_type == "latex":
        return {"source": ""}
    if pad_type == "database":
        return {"columns": [], "rows": [], "groupBy": None}
    return initial_canvas_data(owner_id)


class PadWriteService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def _get_pad(self, pad_id: UUID) -> PadStore:
        pad = (await self.session.execute(
            select(PadStore).where(PadStore.id == pad_id, PadStore.deleted_at.is_(None))
        )).scalar_one_or_none()
        if not pad:
            raise ResourceNotFoundError("Pad not found")
        return pad

    async def _get_pad_metadata(self, pad_id: UUID) -> Any:
        """Metadata projection for ``update_metadata`` (2026-12-23 audit).

        Renaming / tagging / moving a pad used to load the full
        ``PadStore`` entity -- detoasting the whole ``data`` JSONB
        plus preview/wikilinks/content-terms columns -- although the
        metadata path only consumes identity, ownership, sharing and
        snapshot fields (authorization helpers duck-type on them).
        Same projection pattern as comments (#387).
        """
        pad = (await self.session.execute(
            select(
                PadStore.id, PadStore.owner_id, PadStore.display_name,
                PadStore.sharing_policy, PadStore.whitelist,
                PadStore.folder, PadStore.pad_type, PadStore.workspace_id,
                PadStore.created_at, PadStore.updated_at,
            ).where(PadStore.id == pad_id, PadStore.deleted_at.is_(None))
        )).first()
        if not pad:
            raise ResourceNotFoundError("Pad not found")
        return pad

    async def _require_write(self, principal: Principal, pad: Any) -> None:
        # Bound credential (#62 strict): a pad whose single home is
        # another workspace is indistinguishable from nonexistent.
        if principal.workspace_id is not None and pad.workspace_id != principal.workspace_id:
            raise ResourceNotFoundError("Pad not found")
        if not await authorize(self.session, principal, pad, PadAction.WRITE):
            raise PermissionDeniedError("Not authorized to write this pad")


    async def _snapshot_previous(self, principal, pad, reason, reason_detail=None):
        """Immutable git-like snapshot of the pad's current data.

        Folded into the caller's transaction (commit=False): the write
        and its previous version land together or not at all.
        """
        return await PadVersion.create(
            self.session, pad.id, pad.data,
            pad_type=pad.pad_type or "canvas", reason=reason,
            author_id=principal.id,
            author_type=("api_token" if principal.is_api_token else "session"),
            reason_detail=reason_detail, commit=False,
        )

    async def _require_history_access(self, principal, pad):
        """Old versions may hold pre-de-identification content: only
        owner/admin (PadAction.SHARE) may list/read/restore them, even
        when viewers/editors can read the current pad."""
        if principal.workspace_id is not None and pad.workspace_id != principal.workspace_id:
            raise ResourceNotFoundError("Pad not found")
        if not await authorize(self.session, principal, pad, PadAction.SHARE):
            raise PermissionDeniedError(
                "Pad history is restricted to the owner and admins")

    async def _idempotency(
        self,
        principal: Principal,
        operation: str,
        key: Optional[str],
        payload: Any,
    ) -> tuple[Optional[IdempotencyRecordStore], Optional[dict[str, Any]]]:
        # #264: scoped per credential (API token vs browser session)
        # with bounded expiry; pre-#264 rows (scope "") stay replayable
        # through the legacy fallback until they expire.
        from application.idempotency import reserve

        scope = (
            f"api-token:{principal.token_id}"
            if principal.token_id is not None
            else "session"
        )
        return await reserve(
            self.session,
            principal_id=principal.id,
            scope=scope,
            operation=operation,
            key=key,
            payload=payload,
            legacy_scopes=("",),
        )

    async def create_pad(
        self,
        principal: Principal,
        *,
        display_name: str,
        pad_type: str,
        content: Optional[str],
        folder: Optional[str] = None,
        data: Optional[dict[str, Any]] = None,
        tags: Optional[list[str]] = None,
        source_url: Optional[str] = None,
        source_type: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        workspace_id: Optional[UUID] = None,
        locale: Optional[str] = None,
        inbox: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        name = " ".join(display_name.strip().split())
        if not 1 <= len(name) <= 100:
            raise ValidationError("display_name must contain between 1 and 100 characters")
        if pad_type not in VALID_PAD_TYPES:
            raise ValidationError("Unsupported pad type")
        if content is not None and len(content) > MAX_DATA_BYTES:
            raise ValidationError("Initial content exceeds the 2 MB API limit")
        # Atomic create-and-fill for structured pads (Notion CSV import):
        # the rows land in the same transaction as the pad, so a failed
        # import never leaves an empty database pad behind.
        if data is not None:
            if pad_type not in {"database", "kanban", "gantt", "canvas"}:
                raise ValidationError("Initial data is only supported for database, kanban, gantt and canvas pads")
            if not isinstance(data, dict):
                raise ValidationError("Initial data must be an object")
            _check_size(data)
        folder = folder.strip() if folder else None
        folder = folder or None
        if folder and len(folder) > 80:
            raise ValidationError("folder must be 80 characters or fewer")
        # Importers (Recall/Obsidian) attach provenance at creation so a
        # 12k-card import is one request per card, not create+tags+card-meta.
        clean_tags: list[str] = []
        for tag in tags or []:
            cleaned = tag.strip().lstrip("#")[:50]
            if cleaned and cleaned not in clean_tags:
                clean_tags.append(cleaned)
        clean_tags = clean_tags[:20]
        source_url = source_url.strip() if source_url else None
        source_url = source_url or None
        if source_url and (
            len(source_url) > 2048
            or not source_url.lower().startswith(("http://", "https://"))
        ):
            raise ValidationError("source_url must be an http(s) URL of 2048 characters or fewer")
        source_type = (source_type or "").strip()[:30] or None

        # Explicit user rules (#491), creation only: never replayed over
        # the existing library, only matched here against this new pad's
        # own tags/folder/source. Silent auto-tag beyond this is refused
        # by design -- anything else stays a suggestion the user accepts.
        from application.tag_control import rules_for_creation_tags

        added_by_rule = await rules_for_creation_tags(
            self.session, principal.id,
            tags=clean_tags, folder=folder, source_type=source_type,
        )
        for tag in added_by_rule:
            if tag not in clean_tags:
                clean_tags.append(tag)
        clean_tags = clean_tags[:20]

        payload = {"display_name": name, "pad_type": pad_type, "content": content}
        # Keep existing versioned API idempotency hashes stable for clients
        # that do not send a folder, while including it for imports.
        if folder:
            payload["folder"] = folder
        if data is not None:
            payload["data"] = data
        if clean_tags:
            payload["tags"] = clean_tags
        if source_url:
            payload["source_url"] = source_url
        if source_type:
            payload["source_type"] = source_type
        if workspace_id is not None:
            payload["workspace_id"] = str(workspace_id)
        if data is not None and pad_type == "canvas":
            initial = initial_canvas_data(principal.id, data)
        elif data is not None:
            initial = data
        else:
            initial = _initial_data(
                principal.id, pad_type, content, normalize_locale(locale)
            )
        _enforce_schema(pad_type, initial, source="create")
        data = stamp_schema_version(initial)
        _check_size(data)

        record, replay = await self._idempotency(principal, "pad.create", idempotency_key, payload)
        if replay is not None:
            return replay, True

        # Exactly one home (#62 strict): explicit id (editor role),
        # bound credential's workspace, active, else default.
        from application.workspaces import resolve_creation_workspace

        home_workspace_id = await resolve_creation_workspace(
            self.session, principal.id, workspace_id,
            bound=principal.workspace_id,
        )
        pad = PadStore(
            id=uuid4(),
            owner_id=principal.id,
            display_name=name,
            data=data,
            sharing_policy="private",
            whitelist=[],
            pad_type=pad_type,
            folder=folder,
            tags=clean_tags,
            source_url=source_url,
            source_type=source_type,
            ingested_at=datetime.now(timezone.utc) if (source_url or source_type) else None,
            # #255: agent credential (MCP/API token) vs signed-in human.
            created_via="agent" if principal.is_api_token else "session",
            workspace_id=home_workspace_id,
            # #501: captures land in the owner's inbox until triaged;
            # every other create_pad caller leaves this false.
            inbox_captured=inbox,
        )
        self.session.add(pad)
        await self.session.flush()
        await MembershipService(self.session).ensure_owner(pad.id, principal.id)
        response = serialize_pad(pad, include_data=False)
        if record:
            record.response = response
            record.resource_id = pad.id
        await record_audit(
            self.session,
            principal,
            action="pad.created",
            resource_type="pad",
            resource_id=pad.id,
            metadata={"pad_type": pad_type, "workspace_id": str(home_workspace_id)},
        )
        notification = None
        if principal.is_api_token:
            notification = await notify(
                self.session,
                user_id=principal.id,
                type_="agent_write",
                actor_user_id=principal.id,
                actor_type="agent",
                pad_id=pad.id,
                payload={"pad_name": pad.display_name, "action": "created", "count": 1},
            )
        await self.session.commit()
        await publish(notification)
        self._reindex(pad.id)
        schedule_pad_event(pad.owner_id, "pad.created", pad)
        return response, False

    async def append_capture(
        self,
        principal: Principal,
        pad_id: UUID,
        *,
        markdown: str,
        idempotency_key: Optional[str] = None,
    ) -> tuple[dict[str, Any], bool]:
        """Append a captured clip as a new section of a document pad.

        This is the only write a ``capture:write`` token can perform on an
        existing pad (web clipper destination picker, #66): append-only,
        document pads only, write authorization required, optimistic
        concurrency on ``updated_at`` so a concurrent edit is a conflict,
        never a silent overwrite. Existing content is never replaced.
        """
        section = (markdown or "").strip()
        if not section:
            raise ValidationError("capture section must not be empty")
        pad = await self._get_pad(pad_id)
        await self._require_write(principal, pad)
        if pad.pad_type != "document":
            raise ValidationError("capture destination must be a document pad")
        payload = {
            "pad_id": str(pad_id),
            "markdown_sha256": hashlib.sha256(section.encode("utf-8")).hexdigest(),
        }
        record, replay = await self._idempotency(
            principal, "capture.append", idempotency_key, payload
        )
        if replay is not None:
            return replay, True

        data = dict(pad.data) if isinstance(pad.data, dict) else {}
        existing = data.get("content") or ""
        if not isinstance(existing, str):
            raise ValidationError("capture destination content is not text")
        data["content"] = (
            f"{existing.rstrip()}\n\n---\n\n{section}\n" if existing.strip() else f"{section}\n"
        )
        data.setdefault("format", "markdown")
        _enforce_schema(
            pad.pad_type, data, pad_id=pad.id,
            existing=pad.data, source="capture_append",
        )
        data = stamp_schema_version(data)
        _check_size(data)

        previous_version = await self._snapshot_previous(
            principal, pad, "api_capture_append")
        expected_updated_at = pad.updated_at
        updated_at = datetime.now(timezone.utc)
        result = await self.session.execute(
            update(PadStore)
            .where(PadStore.id == pad.id, PadStore.updated_at == expected_updated_at)
            .values(data=data, updated_at=updated_at)
        )
        if result.rowcount == 0:
            pad_id_local = pad.id
            await self.session.rollback()
            current = (await self.session.execute(
                select(PadStore.updated_at).where(PadStore.id == pad_id_local)
            )).scalar_one_or_none()
            raise ConflictError(
                "The pad was modified by another client",
                details={"server_updated_at": current.isoformat() if current else None},
            )
        pad.data = data
        pad.updated_at = updated_at
        response = serialize_pad(pad, include_data=False)
        if record:
            record.response = response
            record.resource_id = pad.id
        await record_audit(
            self.session,
            principal,
            action="pad.capture.appended",
            resource_type="pad",
            resource_id=pad.id,
            metadata={"idempotent": idempotency_key is not None,
                      "previous_version_id": str(previous_version.id)},
        )
        notification = None
        if principal.is_api_token:
            notification = await notify(
                self.session,
                user_id=pad.owner_id,
                type_="agent_write",
                actor_user_id=principal.id,
                actor_type="agent",
                pad_id=pad.id,
                payload={"pad_name": pad.display_name, "action": "updated"},
            )
        await self.session.commit()
        await publish(notification)
        await self._invalidate_cache(pad.id)
        self._reindex(pad.id)
        schedule_pad_event(pad.owner_id, "pad.updated", pad_snapshot(pad))
        return response, False

    async def update_data(
        self,
        principal: Principal,
        pad_id: UUID,
        data: dict[str, Any],
        expected_updated_at: Optional[datetime],
        idempotency_key: Optional[str] = None,
        version_reason: str = "api_update",
        reason_detail: Optional[str] = None,
    ) -> tuple[dict[str, Any], bool]:
        """Replace pad data, snapshotting the previous data first.

        Git-like history (2026-12-28): no API/MCP write ever destroys
        the previous content; the snapshot is protected from pruning
        and carries author + reason. Identical data snapshots nothing.
        """
        if expected_updated_at is None:
            raise PreconditionRequiredError("If-Match is required for pad writes")
        if not isinstance(data, dict):
            raise ValidationError("data must be an object")
        _check_size(data)
        pad = await self._get_pad(pad_id)
        await self._require_write(principal, pad)
        # Strict schema check (#27): new shape deviations reject with
        # 422, deviations already in the stored payload are tolerated
        # (legacy pads stay editable), unknown keys pass through.
        _enforce_schema(
            pad.pad_type, data, pad_id=pad.id,
            existing=pad.data, source="update_data",
        )
        data = stamp_schema_version(data)
        payload = {"pad_id": str(pad_id), "data": data, "expected_updated_at": expected_updated_at.isoformat()}
        record, replay = await self._idempotency(principal, "pad.update_data", idempotency_key, payload)
        if replay is not None:
            return replay, True

        if pad.updated_at != expected_updated_at:
            raise ConflictError(
                "The pad was modified by another client",
                details={"server_updated_at": (
                    pad.updated_at.isoformat() if pad.updated_at else None)},
            )
        previous_version = None
        if pad.data != data:
            previous_version = await self._snapshot_previous(
                principal, pad, version_reason, reason_detail)
        updated_at = datetime.now(timezone.utc)
        result = await self.session.execute(
            update(PadStore)
            .where(PadStore.id == pad.id, PadStore.updated_at == expected_updated_at)
            .values(data=data, updated_at=updated_at)
        )
        if result.rowcount == 0:
            pad_id_local = pad.id
            await self.session.rollback()
            current = (await self.session.execute(
                select(PadStore.updated_at).where(PadStore.id == pad_id_local)
            )).scalar_one_or_none()
            raise ConflictError(
                "The pad was modified by another client",
                details={"server_updated_at": current.isoformat() if current else None},
            )
        response = {"ok": True, "pad_id": str(pad.id),
                    "updated_at": updated_at.isoformat(),
                    "previous_version_id": (
                        str(previous_version.id) if previous_version else None)}
        if record:
            record.response = response
            record.resource_id = pad.id
        await record_audit(
            self.session,
            principal,
            action="pad.data.updated",
            resource_type="pad",
            resource_id=pad.id,
            metadata={"idempotent": idempotency_key is not None,
                      "previous_version_id": response["previous_version_id"],
                      "version_reason": version_reason,
                      "reason": (str(reason_detail)[:500] if reason_detail else None)},
        )
        notification = None
        if principal.is_api_token:
            notification = await notify(
                self.session,
                user_id=pad.owner_id,
                type_="agent_write",
                actor_user_id=principal.id,
                actor_type="agent",
                pad_id=pad.id,
                payload={"pad_name": pad.display_name, "action": "updated"},
            )
        await self.session.commit()
        await publish(notification)
        await self._invalidate_cache(pad.id)
        self._reindex(pad.id)
        snapshot = pad_snapshot(pad)
        snapshot["updated_at"] = updated_at.isoformat()
        schedule_pad_event(pad.owner_id, "pad.updated", snapshot)
        return response, False

    async def update_metadata(
        self,
        principal: Principal,
        pad_id: UUID,
        changes: dict[str, Any],
        expected_updated_at: Optional[datetime],
        idempotency_key: Optional[str] = None,
        reason_detail: Optional[str] = None,
    ) -> tuple[dict[str, Any], bool]:
        if expected_updated_at is None:
            raise PreconditionRequiredError("If-Match is required for pad writes")
        pad = await self._get_pad_metadata(pad_id)
        if "workspace_id" in changes and pad.owner_id != principal.id:
            # Move is owner-only (#62 strict) and indistinguishable
            # from a nonexistent pad, checked before the generic
            # write authorization would answer 403.
            raise ResourceNotFoundError("Pad not found")
        await self._require_write(principal, pad)
        if not changes:
            raise ValidationError("At least one metadata field is required")
        allowed = {"display_name", "theme", "tags", "folder", "workspace_id"}
        if set(changes) - allowed:
            raise ValidationError("Unsupported pad metadata field")
        if "display_name" in changes:
            if changes["display_name"] is None:
                raise ValidationError("display_name cannot be null")
            name = " ".join(str(changes["display_name"]).strip().split())
            if not 1 <= len(name) <= 100:
                raise ValidationError("display_name must contain between 1 and 100 characters")
            changes["display_name"] = name
        if "theme" in changes and changes["theme"] not in (None, "light", "dark"):
            raise ValidationError("theme must be 'light', 'dark', or null")
        if "tags" in changes:
            if not isinstance(changes["tags"], list) or len(changes["tags"]) > 20:
                raise ValidationError("tags must be a list of at most 20 items")
            changes["tags"] = [str(tag).strip()[:50] for tag in changes["tags"] if str(tag).strip()]
        if "folder" in changes:
            changes["folder"] = (str(changes["folder"]).strip()[:80] or None) if changes["folder"] else None
        if "workspace_id" in changes:
            # Move (#62 strict): the pad's single home changes, never
            # multiplies. Owner only, editor role in the target,
            # non-member target = indistinguishable 404, and a bound
            # credential can never move a pad out of its workspace.
            raw_ws = changes["workspace_id"]
            try:
                target_ws = UUID(str(raw_ws))
            except (ValueError, TypeError, AttributeError):
                raise ValidationError("workspace_id must be a workspace UUID") from None
            if principal.workspace_id is not None and target_ws != principal.workspace_id:
                raise ResourceNotFoundError("Pad not found")
            if pad.owner_id != principal.id:
                raise ResourceNotFoundError("Pad not found")
            from application.workspaces import require_workspace_role

            await require_workspace_role(
                self.session, principal.id, target_ws, "editor"
            )
            changes["workspace_id"] = target_ws

        payload = {"pad_id": str(pad_id),
                   "changes": {k: (str(v) if isinstance(v, UUID) else v) for k, v in changes.items()},
                   "expected_updated_at": expected_updated_at.isoformat()}
        record, replay = await self._idempotency(principal, "pad.update_metadata", idempotency_key, payload)
        if replay is not None:
            return replay, True
        updated_at = datetime.now(timezone.utc)
        result = await self.session.execute(
            update(PadStore)
            .where(PadStore.id == pad.id, PadStore.updated_at == expected_updated_at)
            .values(**changes, updated_at=updated_at)
        )
        if result.rowcount == 0:
            current = (await self.session.execute(
                select(PadStore.updated_at).where(PadStore.id == pad.id)
            )).scalar_one_or_none()
            raise ConflictError(
                "The pad was modified by another client",
                details={"server_updated_at": current.isoformat() if current else None},
            )
        response = {"ok": True, "pad_id": str(pad.id), "updated_at": updated_at.isoformat(),
                    **{k: (str(v) if isinstance(v, UUID) else v) for k, v in changes.items()}}
        if record:
            record.response = response
            record.resource_id = pad.id
        await record_audit(
            self.session,
            principal,
            action="pad.metadata.updated",
            resource_type="pad",
            resource_id=pad.id,
            metadata={"fields": sorted(changes),
                      "reason": (str(reason_detail)[:500] if reason_detail else None)},
        )
        await self.session.commit()
        await self._invalidate_cache(pad.id)
        snapshot = pad_snapshot(pad)
        if "display_name" in changes:
            snapshot["display_name"] = changes["display_name"]
        snapshot["updated_at"] = updated_at.isoformat()
        schedule_pad_event(pad.owner_id, "pad.updated", snapshot)
        return response, False


    async def archive_pad(self, principal, pad_id, expected_updated_at,
                          reason_detail=None, idempotency_key=None):
        """Archive = tombstone to trash (owner only), never a purge.

        Content + full version history stay intact and recoverable;
        the pad leaves every readable surface (search/graph/RAG/list
        filter deleted_at). A protected pre-archive snapshot is taken
        in the same transaction. Permanent purge stays session-only.
        """
        if expected_updated_at is None:
            raise PreconditionRequiredError("If-Match is required to archive a pad")
        payload = {"pad_id": str(pad_id),
                   "expected_updated_at": expected_updated_at.isoformat()}
        record, replay = await self._idempotency(
            principal, "pad.archive", idempotency_key, payload)
        if replay is not None:
            return replay, True
        pad = await self._get_pad(pad_id)
        if principal.workspace_id is not None and pad.workspace_id != principal.workspace_id:
            raise ResourceNotFoundError("Pad not found")
        if not await authorize(self.session, principal, pad, PadAction.DELETE):
            raise PermissionDeniedError("Only the pad owner can archive this pad")
        if pad.updated_at != expected_updated_at:
            raise ConflictError("The pad was modified by another client")
        version = await self._snapshot_previous(
            principal, pad, "archive_pad", reason_detail)
        now = datetime.now(timezone.utc)
        result = await self.session.execute(
            update(PadStore)
            .where(PadStore.id == pad.id, PadStore.deleted_at.is_(None),
                   PadStore.updated_at == expected_updated_at)
            .values(deleted_at=now, updated_at=now))
        if result.rowcount == 0:
            await self.session.rollback()
            raise ConflictError("The pad was modified by another client")
        response = {"ok": True, "pad_id": str(pad.id), "archived": True,
                    "deleted_at": now.isoformat(),
                    "updated_at": now.isoformat(),
                    "previous_version_id": str(version.id)}
        if record:
            record.response = response
            record.resource_id = pad.id
        await record_audit(
            self.session, principal, action="pad.archived",
            resource_type="pad", resource_id=pad.id,
            metadata={"previous_version_id": str(version.id),
                      "reason": (str(reason_detail)[:500] if reason_detail else None)})
        await self.session.commit()
        await self._invalidate_cache(pad.id)
        schedule_pad_event(pad.owner_id, "pad.deleted", pad_snapshot(pad))
        return response, False

    async def restore_archived_pad(self, principal, pad_id,
                                   idempotency_key=None):
        """Bring an archived pad back, content/history untouched (owner)."""
        payload = {"pad_id": str(pad_id)}
        record, replay = await self._idempotency(
            principal, "pad.restore_archive", idempotency_key, payload)
        if replay is not None:
            return replay, True
        pad = (await self.session.execute(
            select(PadStore).where(PadStore.id == pad_id,
                                   PadStore.deleted_at.is_not(None))
        )).scalar_one_or_none()
        if not pad or pad.owner_id != principal.id:
            raise ResourceNotFoundError("Pad not found in archive")
        if principal.workspace_id is not None and pad.workspace_id != principal.workspace_id:
            raise ResourceNotFoundError("Pad not found in archive")
        now = datetime.now(timezone.utc)
        result = await self.session.execute(
            update(PadStore)
            .where(PadStore.id == pad.id, PadStore.deleted_at.is_not(None))
            .values(deleted_at=None, updated_at=now))
        if result.rowcount == 0:
            await self.session.rollback()
            raise ResourceNotFoundError("Pad not found in archive")
        response = {"ok": True, "pad_id": str(pad.id), "archived": False,
                    "updated_at": now.isoformat()}
        if record:
            record.response = response
            record.resource_id = pad.id
        await record_audit(
            self.session, principal, action="pad.restored_from_archive",
            resource_type="pad", resource_id=pad.id, metadata={})
        await self.session.commit()
        await self._invalidate_cache(pad.id)
        self._reindex(pad.id)
        schedule_pad_event(pad.owner_id, "pad.updated", pad_snapshot(pad))
        return response, False

    async def _get_pad_any_state(self, pad_id):
        pad = (await self.session.execute(
            select(PadStore).where(PadStore.id == pad_id)
        )).scalar_one_or_none()
        if not pad:
            raise ResourceNotFoundError("Pad not found")
        return pad

    async def list_pad_versions(self, principal, pad_id, limit=50):
        pad = await self._get_pad_any_state(pad_id)
        await self._require_history_access(principal, pad)
        return await PadVersion.list_for_pad(
            self.session, pad_id, limit=max(1, min(int(limit), 200)))

    async def get_pad_version(self, principal, pad_id, version_id):
        pad = await self._get_pad_any_state(pad_id)
        await self._require_history_access(principal, pad)
        version = (await self.session.execute(
            select(PadVersion).where(PadVersion.id == version_id,
                                     PadVersion.pad_id == pad_id)
        )).scalar_one_or_none()
        if not version:
            raise ResourceNotFoundError("Version not found")
        return version

    async def restore_pad_version(self, principal, pad_id, version_id,
                                  expected_updated_at, reason_detail=None,
                                  idempotency_key=None):
        """Restore an old version; current data is snapshotted first
        (pre-restore, protected) so restoring never destroys history."""
        version = await self.get_pad_version(principal, pad_id, version_id)
        if not isinstance(version.data, dict):
            raise ValidationError("This version has no restorable data")
        return await self.update_data(
            principal, pad_id, dict(version.data), expected_updated_at,
            idempotency_key, version_reason="pre-restore",
            reason_detail=reason_detail or f"restore version {version_id}")

    @staticmethod
    def _reindex(pad_id: UUID) -> None:
        """Keep semantic search current for writes that have no browser to index them."""
        from services.pad_indexing import schedule_pad_indexing
        schedule_pad_indexing(pad_id)
        # Attachment text (#466) is local extraction, independent of
        # Ollama: schedule it alongside, never inside, semantic indexing.
        from services.attachment_search import schedule_attachment_indexing
        schedule_attachment_indexing(pad_id)

    async def _invalidate_cache(self, pad_id: UUID) -> None:
        try:
            from cache import RedisClient
            redis = await RedisClient.get_instance()
            await redis.delete(f"pad:{pad_id}")
        except Exception:
            logger.warning("Could not invalidate pad cache for %s", pad_id, exc_info=True)
