"""Delegation mandate columns shared by MCP keys and API tokens (#275).

A credential may delegate to a sub-credential of the same kind under a
bounded, expiring mandate: the delegate's scopes are a subset of the
mandant's, its daily budgets and expiry never exceed the mandant's, it
inherits the mandant's workspace binding and approval mode, and
revoking the mandant revokes the whole subtree. Enforcement lives in
application.agent_delegation plus the two credential services; these
columns only carry the mandate link.

Defaults are the safe ones: ``delegated_from_id`` NULL and
``delegation_depth`` 0 for every pre-existing credential, and
``allow_delegation`` false, so no existing key or token can mint a
delegate until its owner explicitly opts it in.
"""

from sqlalchemy import Boolean, Column, ForeignKey, Integer, text
from sqlalchemy import UUID as SQLUUID
from sqlalchemy.orm import declared_attr

from .base_model import SCHEMA_NAME


class DelegationColumns:
    @declared_attr
    def delegated_from_id(cls):
        # Self-reference: a delegate is the same kind of credential as
        # its mandant. CASCADE only fires if the mandant row itself is
        # deleted (account erasure deletes the whole subtree anyway);
        # normal revocation is a revoked_at stamp cascaded in code so
        # the audit chain keeps every row.
        return Column(
            SQLUUID(as_uuid=True),
            ForeignKey(f"{SCHEMA_NAME}.{cls.__tablename__}.id",
                       ondelete="CASCADE"),
            nullable=True,
            default=None,
        )

    # Opt-in, owner-controlled: false (default) = this credential can
    # never mint a delegate, however it is presented.
    allow_delegation = Column(
        Boolean, nullable=False, default=False, server_default=text("false"))
    # 0 = root credential minted by the owner; a delegate is its
    # mandant's depth + 1, capped in application.agent_delegation.
    delegation_depth = Column(
        Integer, nullable=False, default=0, server_default=text("0"))
