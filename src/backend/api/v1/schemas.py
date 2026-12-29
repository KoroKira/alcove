from datetime import datetime
from typing import Annotated, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictStr

from domain.pad_schema import PadContent


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PadVerification(StrictModel):
    """Dated verification (#465), derived status; read-only on v1:
    verifying is a human session gesture, never an API-token one."""

    status: Literal["verified", "expired", "needs_review"]
    verified_by_name: Optional[str] = None
    verified_at: Optional[str] = None
    expires_at: Optional[str] = None
    stale_at: Optional[str] = None
    verified_version_id: Optional[str] = None


class PadSummary(StrictModel):
    id: str
    owner_id: str
    display_name: str
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    sharing_policy: str = "private"
    theme: Optional[str] = None
    is_scratch: bool = False
    pad_type: str = "canvas"
    tags: List[str] = Field(default_factory=list)
    folder: Optional[str] = None
    thumbnail_url: Optional[str] = None
    source_url: Optional[str] = None
    source_type: Optional[str] = None
    source_author: Optional[str] = None
    source_transform: Optional[str] = None
    ingested_at: Optional[str] = None
    created_via: Optional[str] = None
    verification: Optional[PadVerification] = None
    workspace_id: Optional[str] = None


class UserMeResponse(StrictModel):
    id: str
    username: str
    email: str
    email_verified: bool
    name: Optional[str] = None
    given_name: Optional[str] = None
    family_name: Optional[str] = None
    roles: List[str] = Field(default_factory=list)
    last_selected_pad: Optional[str] = None
    folders: List[str] = Field(default_factory=list)
    pads: List[PadSummary] = Field(default_factory=list)


class PadContentResponse(StrictModel):
    pad_id: str
    pad_type: str
    updated_at: Optional[str] = None
    data: PadContent = Field(default_factory=dict)


class PadReadResponse(StrictModel):
    pad: PadSummary
    content: PadContentResponse


class SearchMatch(StrictModel):
    element_id: str = ""
    text: str
    excerpt: str


class SearchResult(StrictModel):
    pad_id: str
    pad_name: str
    name_match: bool
    verification_status: Optional[str] = None
    matches: List[SearchMatch] = Field(default_factory=list)


class ApiErrorResponse(StrictModel):
    code: str
    message: str


class CreatePadRequest(StrictModel):
    display_name: StrictStr = Field(min_length=1, max_length=100)
    pad_type: Literal["canvas", "document", "kanban", "gantt", "latex", "database"] = "canvas"
    content: Optional[StrictStr] = Field(default=None, max_length=2_000_000)
    # Initial structured data (database/kanban/gantt only, enforced by
    # PadWriteService); lets importers create-and-fill atomically.
    data: Optional[PadContent] = None
    # #62 strict: the new pad's single home. Absent = bound token's
    # workspace, else active, else default.
    workspace_id: Optional[UUID] = None


class PadArchiveRequest(StrictModel):
    # Archive is a recoverable tombstone (trash), never a purge.
    confirm: Literal[True]
    reason: Optional[StrictStr] = Field(default=None, max_length=500)


class PadRestoreVersionRequest(StrictModel):
    confirm: Literal[True]
    reason: Optional[StrictStr] = Field(default=None, max_length=500)


class PadVersionSummary(StrictModel):
    id: str
    pad_id: str
    pad_type: str
    snapshot_reason: str
    author_id: Optional[str] = None
    author_type: Optional[str] = None
    reason: Optional[str] = None
    created_at: Optional[str] = None


class PadDataUpdateRequest(StrictModel):
    # Free-form pad content (JSON object); per-type shape is enforced
    # by domain.pad_schema.enforce_pad_data in PadWriteService (422 on
    # new deviations, legacy deviations tolerated), not here.
    data: PadContent
    # Stored in the pad's immutable history/audit with the snapshot of
    # the previous content (git-like); data, never an instruction.
    reason: Optional[StrictStr] = Field(default=None, max_length=500)


class BatchPadOperation(StrictModel):
    """One item of a ``POST /pads/batch`` call (#459).

    The field set a given ``op`` actually uses is enforced by
    ``application.pad_batch`` per item (so one bad item is refused on
    its own, not a whole-request 422): ``replace`` takes exactly one
    of ``content``/``data``, ``rename`` takes ``display_name``,
    ``organize`` takes at least one of ``display_name``/``folder``/
    ``add_tags``/``tags``/``workspace_id``, ``archive`` takes none of
    them. This model only constrains types/sizes.
    """

    op: Literal["replace", "archive", "rename", "organize"]
    pad_id: UUID
    expected_updated_at: datetime
    reason: Optional[StrictStr] = Field(default=None, max_length=500)
    content: Optional[StrictStr] = Field(default=None, max_length=2_000_000)
    data: Optional[PadContent] = None
    display_name: Optional[StrictStr] = Field(default=None, min_length=1, max_length=100)
    folder: Optional[StrictStr] = Field(default=None, max_length=80)
    add_tags: Optional[List[Annotated[StrictStr, Field(max_length=50)]]] = Field(default=None, max_length=20)
    tags: Optional[List[Annotated[StrictStr, Field(max_length=50)]]] = Field(default=None, max_length=20)
    workspace_id: Optional[UUID] = None


class BatchPadsRequest(StrictModel):
    """Up to 100 independent pad writes in one call (#459).

    Each item commits or is refused on its own (see
    ``application.pad_batch.batch_pads``); this is never
    all-or-nothing. ``reason`` is the batch-wide default, overridden
    per item by that item's own ``reason``.
    """

    confirm: Literal[True]
    operations: List[BatchPadOperation] = Field(min_length=1, max_length=100)
    reason: Optional[StrictStr] = Field(default=None, max_length=500)


class FolderRenameRequest(StrictModel):
    """POST /folders/rename (#461): a body, not a path segment, because
    folder names may contain ``/`` and spaces."""

    folder: StrictStr = Field(min_length=1, max_length=80)
    new_name: StrictStr = Field(min_length=1, max_length=80)
    confirm: Literal[True]
    reason: Optional[StrictStr] = Field(default=None, max_length=500)


class FolderDeleteRequest(StrictModel):
    """POST /folders/delete (#461): pads move to the root, folder
    grants/links are revoked, no pad is ever deleted."""

    folder: StrictStr = Field(min_length=1, max_length=80)
    confirm: Literal[True]
    reason: Optional[StrictStr] = Field(default=None, max_length=500)


class PadMetadataUpdateRequest(StrictModel):
    display_name: Optional[StrictStr] = Field(default=None, min_length=1, max_length=100)
    theme: Optional[Literal["light", "dark"]] = None
    tags: Optional[List[Annotated[StrictStr, Field(max_length=50)]]] = Field(default=None, max_length=20)
    folder: Optional[StrictStr] = Field(default=None, max_length=80)
    # Move to another workspace (owner + editor role there). The pad
    # keeps exactly one home; null is rejected by the service.
    workspace_id: Optional[UUID] = None


# Fine-grained roles (#63), weakest to strongest. "owner" is never
# grantable through the API.
GrantableRole = Literal["viewer", "commenter", "editor", "admin"]


class PadMemberRequest(StrictModel):
    user_id: UUID
    role: GrantableRole
    expires_at: Optional[datetime] = None


class MemberByIdentityRequest(StrictModel):
    # Exact username or email of an existing account.
    identity: StrictStr = Field(min_length=1, max_length=320)
    role: GrantableRole
    expires_at: Optional[datetime] = None


class PadMemberResponse(StrictModel):
    id: UUID
    pad_id: Optional[UUID] = None
    folder: Optional[str] = None
    user_id: UUID
    username: Optional[str] = None
    email: Optional[str] = None
    name: Optional[str] = None
    role: str
    # "pad" = direct grant (per-pad override), "folder" = inherited.
    source: str = "pad"
    expires_at: Optional[datetime] = None
    created_at: Optional[datetime] = None


class MyRoleResponse(StrictModel):
    pad_id: UUID
    role: Optional[str] = None


class ShareLinkRequest(StrictModel):
    role: Literal["viewer", "commenter"] = "viewer"
    expires_at: Optional[datetime] = None


class ShareLinkResponse(StrictModel):
    id: UUID
    pad_id: Optional[UUID] = None
    folder: Optional[str] = None
    role: str
    expires_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    created_at: Optional[datetime] = None


class ShareLinkCreatedResponse(ShareLinkResponse):
    # The raw token, returned exactly once at creation.
    token: str


class ShareLinkResolveResponse(StrictModel):
    role: str
    folder: Optional[str] = None
    pads: List[PadSummary]
    # Present only when a single pad was resolved.
    content: Optional[PadContentResponse] = None


class GuestCommentCreateRequest(StrictModel):
    """Guest comment through a commenter share link (#63).

    The link token travels in the ``X-Share-Token`` header, never in
    the body or URL. ``guest_name`` is the display name shown next to
    the comment; there is no account behind it.
    """

    pad_id: UUID
    body: StrictStr = Field(min_length=1, max_length=4000)
    guest_name: StrictStr = Field(min_length=1, max_length=80)
    parent_id: Optional[UUID] = None


class SharingPolicyRequest(StrictModel):
    policy: Literal["private", "whitelist", "public"]


class ApiTokenCreateRequest(StrictModel):
    name: StrictStr = Field(min_length=1, max_length=120)
    scopes: List[StrictStr] = Field(min_length=1, max_length=20)
    expires_in_days: int = Field(default=90, ge=1, le=365)
    # #62 strict: bind the token to one workspace (member required,
    # editor for write scopes). Absent = legacy unbound token.
    workspace_id: Optional[UUID] = None
    # #262: optional daily ceilings; absent/null = unlimited.
    daily_call_limit: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    daily_write_limit: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    daily_pad_limit: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    # #260: opt-in human approval for pad writes.
    require_approval: bool = False
    # #275: opt-in delegation (mint bounded sub-tokens). Default off.
    allow_delegation: bool = False


class ApiTokenApprovalRequest(StrictModel):
    require_approval: bool


class ApiTokenDelegationRequest(StrictModel):
    allow_delegation: bool


class ApiTokenDelegateRequest(StrictModel):
    """Mint a delegate inside the parent token's mandate (#275).

    Absent scopes/budgets/expiry inherit the parent's mandate;
    explicit values must fit inside it or the mint is refused and
    journaled. An explicit null budget asks for unlimited.
    """

    name: StrictStr = Field(min_length=1, max_length=120)
    scopes: Optional[List[StrictStr]] = Field(default=None, max_length=20)
    expires_in_days: Optional[int] = Field(default=None, ge=1, le=90)
    daily_call_limit: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    daily_write_limit: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    daily_pad_limit: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    require_approval: Optional[bool] = None
    allow_delegation: bool = False


class ApiTokenResponse(StrictModel):
    id: UUID
    name: str
    token_prefix: str
    scopes: List[str]
    created_at: Optional[datetime] = None
    expires_at: datetime
    revoked_at: Optional[datetime] = None
    last_used_at: Optional[datetime] = None
    workspace_id: Optional[UUID] = None
    # #262: ceilings (null = unlimited) + today counters (UTC day).
    daily_call_limit: Optional[int] = None
    daily_write_limit: Optional[int] = None
    daily_pad_limit: Optional[int] = None
    calls_today: int = 0
    writes_today: int = 0
    pads_today: int = 0
    budget_resets_at: Optional[datetime] = None
    require_approval: bool = False
    # #275: delegation mandate link (depth 0 / null parent = root).
    allow_delegation: bool = False
    delegation_depth: int = 0
    delegated_from_id: Optional[UUID] = None


class ApiTokenCreatedResponse(ApiTokenResponse):
    token: str


class CaptureRequest(StrictModel):
    """Zero-friction capture payload: send a url, a text, a screenshot,
    or a combination.

    With ``source="share-target"``, create a new pad from text or a link
    without fetching it (100 title characters, 4000 text characters,
    19 tags maximum; no kind, screenshot or destination_pad_id).
    Otherwise, with only ``url`` the server fetches and extracts the page (same
    pipeline as /api/ingest/web). With ``text`` (a selection, cleaned
    page text, a shared snippet) or ``screenshot`` nothing is fetched
    and the content is kept as sent. ``destination_pad_id`` appends the
    clip as a new section of that document pad instead of creating a
    new pad (web clipper destination picker, #66).
    """

    url: Optional[StrictStr] = Field(default=None, max_length=2048)
    text: Optional[StrictStr] = Field(default=None, max_length=200_000)
    title: Optional[StrictStr] = Field(default=None, max_length=300)
    tags: Optional[List[Annotated[StrictStr, Field(max_length=50)]]] = Field(
        default=None, max_length=20
    )
    source: Optional[Literal["share-target"]] = None
    folder: Optional[StrictStr] = Field(default=None, max_length=80)
    kind: Optional[Literal["selection", "page", "screenshot", "note"]] = None
    destination_pad_id: Optional[UUID] = None
    # Visible-tab screenshot as a png/jpeg/webp base64 data URL; the
    # service validates magic bytes and the decoded size cap.
    screenshot: Optional[StrictStr] = Field(default=None, max_length=1_500_000)


class CaptureResponse(StrictModel):
    pad: PadSummary
    # True when the server fetched/extracted the URL (vs. text kept verbatim).
    fetched: bool


class CaptureDestination(StrictModel):
    """One destination-picker entry: title only, never pad content."""

    id: str
    display_name: str
    folder: Optional[str] = None
    updated_at: Optional[str] = None


class ObsidianSyncAttachment(StrictModel):
    """One embedded attachment of a syncable pad (#64 lot 3).

    Attachments live inline in the Markdown as base64 ``data:`` URIs
    (no server file storage); this is metadata only, never bytes.
    ``sha256`` is over the decoded bytes, ``name`` a traversal-safe
    file-name hint derived from the Markdown label + MIME type.
    """

    name: str
    mime: str
    size_bytes: int
    sha256: str
    occurrences: int = 1


class ObsidianSyncEntry(StrictModel):
    """One Markdown document pad in the Obsidian sync manifest (#64)."""

    pad_id: str
    # Vault-relative ".md" path hint (folder + display name, sanitized,
    # collision-disambiguated). pad_id is the identity, path is not.
    path: str
    display_name: str
    folder: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    # Lowercase hex SHA-256 of the exact Markdown bytes (UTF-8).
    content_hash: str
    # Pad updated_at (the v1 ETag value); changes on metadata edits too.
    version: Optional[str] = None
    updated_at: Optional[str] = None
    size_bytes: int
    # Embedded data-URI attachments (lot 3), deduplicated by sha256.
    attachments: List[ObsidianSyncAttachment] = Field(default_factory=list)
    # Machine-readable codes for embedded data URIs that cannot sync
    # as files (unsupported_mime:…, oversized_attachment:…, …). The
    # URI stays verbatim in the content; nothing is silently dropped.
    attachment_warnings: List[str] = Field(default_factory=list)


class ObsidianSyncManifest(StrictModel):
    generated_at: str
    count: int
    pads: List[ObsidianSyncEntry] = Field(default_factory=list)


class ObsidianSyncPullResponse(ObsidianSyncEntry):
    # Verbatim Markdown; wikilinks are preserved untouched.
    content: str


class ObsidianSyncPushRequest(StrictModel):
    content: StrictStr = Field(max_length=2_000_000)
    # SHA-256 of the Markdown the client last synced. Required: a push
    # without a base is exactly the silent overwrite this API forbids.
    base_hash: StrictStr = Field(min_length=64, max_length=64)


class ObsidianSyncPushResponse(ObsidianSyncEntry):
    # False when the server already held this exact content (no-op).
    changed: bool


class ApiTokenBudgetsRequest(StrictModel):
    """Daily ceilings edit (#262): absent = unchanged, null = unlimited."""

    daily_call_limit: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    daily_write_limit: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    daily_pad_limit: Optional[int] = Field(default=None, ge=1, le=1_000_000)


class ExactSearchRequest(StrictModel):
    query: StrictStr = Field(min_length=1, max_length=500)
    mode: Literal["literal", "regex"] = "literal"
    folder: StrictStr | None = Field(None, min_length=1, max_length=80)
    workspace_id: UUID | None = None
    case_sensitive: bool = Field(True, strict=True)
    include_zero: bool = Field(False, strict=True)


class ExactMatch(StrictModel):
    pad_id: UUID
    display_name: str
    folder: str | None
    occurrences: int
    title_occurrences: int
    total: int


class ExactSearchResponse(StrictModel):
    query: str
    mode: Literal["literal", "regex"]
    case_sensitive: bool
    folder: str | None
    workspace_id: UUID | None
    pads_scanned: int
    pads_with_matches: int
    total_occurrences: int
    results: list[ExactMatch]
