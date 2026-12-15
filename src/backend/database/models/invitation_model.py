"""Invite-only account onboarding. Raw invitation tokens are never stored."""
from sqlalchemy import Column, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.types import DateTime
from .base_model import Base, BaseModel, SCHEMA_NAME

class InvitationStore(Base, BaseModel):
    __tablename__ = "invitations"
    __table_args__ = (Index("ix_invitations_email", "email"), Index("ix_invitations_token_hash", "token_hash"), {"schema": SCHEMA_NAME})
    email = Column(String(320), nullable=False)
    token_hash = Column(String(64), nullable=False, unique=True)
    created_by = Column(PGUUID(as_uuid=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    accepted_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    keycloak_user_id = Column(String(64), nullable=True)

class InvitationRequestStore(Base, BaseModel):
    __tablename__ = "invitation_requests"
    __table_args__ = (Index("ix_invitation_requests_email", "email"), Index("ix_invitation_requests_status", "status"), {"schema": SCHEMA_NAME})
    email = Column(String(320), nullable=False)
    message = Column(Text, nullable=False, default="")
    status = Column(String(20), nullable=False, default="pending")
    ip_hash = Column(String(64), nullable=True)
