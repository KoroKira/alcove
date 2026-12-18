"""Small transactional audit writer used by security-sensitive mutations."""

from typing import Any, Optional
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from database.models.audit_event_model import AuditEventStore
from application.principal import Principal


async def record_audit(
    session: AsyncSession,
    principal: Optional[Principal],
    *,
    action: str,
    resource_type: str,
    resource_id: Optional[UUID] = None,
    metadata: Optional[dict[str, Any]] = None,
    mcp_api_key_id: Optional[UUID] = None,
    api_token_id: Optional[UUID] = None,
    chain: bool = False,
) -> AuditEventStore:
    """Append one audit event.

    ``chain=True`` (#261) links the event into the owner's tamper-evident
    agent-journal hash chain; use it for credential lifecycle and agent
    actions. Plain audit events stay unchained.
    """
    event = AuditEventStore(
        actor_user_id=principal.id if principal else None,
        # #275: delegation events are attributed to the mandant token
        # even when a browser session mints the delegate, so the
        # journal filter by mandant shows the whole mandate chain.
        api_token_id=api_token_id if api_token_id is not None else (
            principal.token_id if principal and principal.is_api_token else None),
        mcp_api_key_id=mcp_api_key_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        event_metadata=metadata or {},
    )
    if chain:
        from application.agent_journal import chain_event

        await chain_event(session, event)
    session.add(event)
    return event
