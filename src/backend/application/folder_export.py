"""Owner-only folder archives for scoped API credentials."""
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from application.audit import record_audit
from application.errors import ResourceNotFoundError, ValidationError
from application.pad_exports import ExportArchiveWriter
from application.workspaces import resolve_bound_scope
from database.models import PadStore, UserStore
from database.models.version_model import PadVersion

MAX_PADS = 500
BATCH = 50


async def build_folder_export(session, principal, fileobj, *, folder,
                              include_trash=False, include_versions=False):
    workspace = await resolve_bound_scope(session, principal.id, None, principal.workspace_id)
    filters = [PadStore.owner_id == principal.id, PadStore.folder == folder]
    if workspace is not None:
        filters.append(PadStore.workspace_id == workspace)
    known = await session.scalar(select(PadStore.id).where(*filters).limit(1))
    if known is None:
        # The account folder registry has no workspace dimension.
        folders = [] if workspace else await session.scalar(
            select(UserStore.folders).where(UserStore.id == principal.id))
        if folder not in (folders or []):
            raise ResourceNotFoundError("Folder not found")
    if not include_trash:
        filters.append(PadStore.deleted_at.is_(None))
    ids = list(await session.scalars(
        select(PadStore.id).where(*filters).order_by(PadStore.id).limit(MAX_PADS + 1)))
    if len(ids) > MAX_PADS:
        raise ValidationError(f"At least {len(ids)} pads, maximum {MAX_PADS}")

    scope = dict(type="folder", folder=folder, include_trash=include_trash,
                 include_versions=include_versions)
    writer = ExportArchiveWriter(fileobj)
    counts = dict(pads=0, trashed_pads=0, versions=0)
    try:
        for start in range(0, len(ids), BATCH):
            batch = ids[start:start + BATCH]
            conditions = [*filters, PadStore.id.in_(batch)]
            pads = (await session.scalars(select(PadStore).where(*conditions)
                                          .order_by(PadStore.id)
                                          .execution_options(populate_existing=True))).all()
            if len(pads) != len(batch):
                raise ValidationError("Folder changed during export, retry")
            await run_in_threadpool(writer.add_pads, pads)
            counts["pads"] += len(pads)
            counts["trashed_pads"] += sum(p.deleted_at is not None for p in pads)
            del pads
            if include_versions:
                stmt = (select(PadVersion).join(PadStore, PadStore.id == PadVersion.pad_id)
                        .where(*conditions).order_by(PadVersion.pad_id, PadVersion.id)
                        .execution_options(yield_per=BATCH))
                cursor = await session.stream_scalars(stmt)
                try:
                    async for versions in cursor.partitions(BATCH):
                        await run_in_threadpool(writer.add_versions, versions)
                        counts["versions"] += len(versions)
                finally:
                    await cursor.close()
        await run_in_threadpool(writer.finish, scope=scope)
    except BaseException:
        writer.abort()
        raise
    await record_audit(session, principal, action="folder.exported", resource_type="folder",
                       metadata={**scope, "counts": counts})
    await session.commit()
