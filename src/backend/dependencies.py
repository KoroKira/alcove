import jwt
import time
import logging
from typing import Optional, Dict, Any, Tuple
from uuid import UUID
import os
import asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi import Request, HTTPException, Depends

from cache import RedisClient
from domain.session import Session
from domain.user import User
from domain.pad import Pad
from application.authorization import PadAction, authorize
from coder import CoderAPI
from database.database import get_session
from database.models import PadStore

logger = logging.getLogger(__name__)

# oidc_config for session creation and user sessions
oidc_config = {
    'server_url': os.getenv('OIDC_SERVER_URL'),
    # Internal URL for server-side OIDC calls (token exchange, JWKS).
    # Defaults to server_url when not set (e.g. on Linux with host networking).
    'internal_server_url': os.getenv('OIDC_INTERNAL_URL') or os.getenv('OIDC_SERVER_URL'),
    'realm': os.getenv('OIDC_REALM'),
    'client_id': os.getenv('OIDC_CLIENT_ID'),
    'client_secret': os.getenv('OIDC_CLIENT_SECRET'),
    'redirect_uri': os.getenv('REDIRECT_URI')
}

async def get_session_domain() -> Session:
    """Get a Session domain instance for the current request."""
    redis_client = await RedisClient.get_instance()
    return Session(redis_client, oidc_config)

class UserSession:
    """
    Unified user session model that integrates authentication data with user information.
    This provides a single interface for accessing both token data and user details.
    """
    def __init__(self, access_token: str, token_data: dict, session_domain: Session, user_id: UUID = None, verified_claims: Optional[Dict[str, Any]] = None):
        self.access_token = access_token
        self._user_data = None
        self._session_domain = session_domain

        # Dev mode: skip OIDC/JWT entirely, use the stored session data directly
        if token_data.get('dev_session'):
            self.token_data = {
                'sub': token_data.get('sub', '00000000-0000-0000-0000-000000000001'),
                'preferred_username': token_data.get('username', 'local'),
                'email': token_data.get('email', 'local@localhost'),
                'name': token_data.get('name', 'Local User'),
                'email_verified': True,
                'exp': time.time() + 86400 * 365,
            }
            return

        # Claims already verified by UserSession.create (the async
        # path): trust them as-is, no second verification.
        if verified_claims is not None:
            self.token_data = verified_claims
            return

        # Synchronous fallback for non-async callers. The JWKS client
        # is a cached process-wide singleton with a 2 s fetch timeout
        # (domain/session.py); async callers must use create() so a
        # cache-miss fetch never blocks the event loop.
        try:
            self.token_data = self._session_domain.verify_token_sync(access_token)

        except jwt.InvalidTokenError as e:
            # NEVER log the exception message: PyJWT often includes token
            # bytes / claim values in `str(e)`, which would end up in log
            # aggregation. Log the class only.
            logger.warning("Invalid authentication token (%s)", e.__class__.__name__)
            raise ValueError("Invalid authentication token")

    @classmethod
    async def create(cls, access_token, token_data, session_domain):
        """Build a UserSession verifying the token exactly once,
        off the event loop (JWKS lookup in a thread, cached client,
        2 s fetch bound). Raises ValueError on an invalid token,
        same contract as the synchronous constructor."""
        if token_data.get('dev_session'):
            return cls(access_token, token_data, session_domain)
        try:
            claims = await session_domain.verify_token(access_token)
        except jwt.InvalidTokenError as e:
            # Class only, never the message (may carry token bytes).
            logger.warning("Invalid authentication token (%s)", e.__class__.__name__)
            raise ValueError("Invalid authentication token") from None
        return cls(access_token, token_data, session_domain,
                   verified_claims=claims)

    @property
    def is_authenticated(self) -> bool:
        """Check if the session is authenticated"""
        return bool(self.access_token and self.id)
    
    @property
    def id(self) -> UUID:
        """Get user ID from token data"""
        return UUID(self.token_data.get("sub"))
    
    @property
    def email(self) -> str:
        """Get user email from token data"""
        return self.token_data.get("email", "")
    
    @property
    def email_verified(self) -> bool:
        """Get email verification status from token data"""
        return self.token_data.get("email_verified", False)
    
    @property
    def username(self) -> str:
        """Get username from token data"""
        return self.token_data.get("preferred_username", "")
    
    @property
    def name(self) -> str:
        """Get full name from token data"""
        return self.token_data.get("name", "")
    
    @property
    def given_name(self) -> str:
        """Get given name from token data"""
        return self.token_data.get("given_name", "")
    
    @property
    def family_name(self) -> str:
        """Get family name from token data"""
        return self.token_data.get("family_name", "")
    
    @property
    def roles(self) -> list:
        """Get user roles from token data"""
        return self.token_data.get("realm_access", {}).get("roles", [])
    
    @property
    def is_admin(self) -> bool:
        """Check if user has admin role"""
        return "admin" in self.roles

class AuthDependency:
    """
    Authentication dependency that validates session tokens and provides
    a unified UserSession object for route handlers.
    """
    def __init__(self, auto_error: bool = True, require_admin: bool = False):
        self.auto_error = auto_error
        self.require_admin = require_admin

    async def __call__(self, request: Request) -> Optional[UserSession]:
        # Get session ID from cookies
        session_id = request.cookies.get('session_id')
        
        # Get session domain instance
        current_session_domain = await get_session_domain()

        # Handle missing session ID
        if not session_id:
            return self._handle_auth_error("Not authenticated")
            
        # Get session data from Redis
        session_data = await current_session_domain.get(session_id)
        if not session_data:
            return self._handle_auth_error("Not authenticated")
            
        # Handle token expiration
        if current_session_domain.is_token_expired(session_data):
            # Try to refresh the token
            success, new_session_data = await current_session_domain.refresh_token(session_id, session_data)
            if not success:
                await current_session_domain.delete(session_id)
                return self._handle_auth_error("Session expired")
            session_data = new_session_data
        
        # Create user session object
        try:
            user_session = await UserSession.create(
                access_token=session_data.get('access_token'),
                token_data=session_data,
                session_domain=current_session_domain
            )
        except (ValueError, TypeError):
            # A malformed, revoked, or incorrectly-issued JWT is an auth
            # failure, never an application error. Remove the unusable server
            # session so subsequent requests do not repeatedly trigger JWT
            # parsing and return a stable 401 to the client.
            if session_id:
                await current_session_domain.delete(session_id)
            return self._handle_auth_error("Invalid session")
        
        # Check admin requirement if specified
        if self.require_admin and not user_session.is_admin:
            return self._handle_auth_error("Admin privileges required", status_code=403)
            
        return user_session
        
    def _handle_auth_error(self, detail: str, status_code: int = 401) -> Optional[None]:
        """Handle authentication errors based on auto_error setting"""
        if self.auto_error:
            headers = {"WWW-Authenticate": "Bearer"} if status_code == 401 else None
            raise HTTPException(
                status_code=status_code,
                detail=detail,
                headers=headers,
            )
        return None

# Create dependency instances for use in route handlers
require_auth = AuthDependency(auto_error=True)
optional_auth = AuthDependency(auto_error=False)
require_admin = AuthDependency(auto_error=True, require_admin=True)

def get_coder_api():
    """
    Dependency that provides a CoderAPI instance.
    """
    return CoderAPI()


def get_optional_coder_api():
    """Return the optional Coder integration when it is configured."""
    # Coder is not required by the rest of Alcove. Check its two required
    # settings before constructing the client so an incomplete configuration
    # cannot turn dashboard polling into a server error.
    if not os.getenv("CODER_API_KEY") or not os.getenv("CODER_URL"):
        return None
    return CoderAPI()

class PadAccess:
    """
    Dependency for handling pad access control, by fine-grained action (#63).
    Usage:
    - require_pad_access = PadAccess()  # read
    - require_pad_write = PadAccess(PadAction.WRITE)  # editor and above
    - require_pad_share = PadAccess(PadAction.SHARE)  # admin and owner
    - require_pad_delete = PadAccess(PadAction.DELETE)  # owner only
    """
    _DENIED = {
        PadAction.READ: "Not authorized to access this pad",
        PadAction.COMMENT: "Not authorized to comment on this pad",
        PadAction.WRITE: "Not authorized to write this pad",
        PadAction.SHARE: "Only the pad owner or an admin can perform this operation",
        PadAction.DELETE: "Only the pad owner can delete this pad",
    }

    def __init__(self, action: PadAction = PadAction.READ, require_owner: bool = False):
        # require_owner kept for call-site compatibility: it meant the old
        # owner-only share check, which is PadAction.SHARE since #63
        # (admins manage sharing; delete is its own owner-only action).
        self.action = PadAction.SHARE if require_owner else action

    async def __call__(
        self,
        pad_id: UUID,
        user: UserSession = Depends(require_auth),
        session: AsyncSession = Depends(get_session)
    ) -> Tuple[Pad, UserSession]:
        # Authorize against the current SQL row before consulting Redis. The
        # cached domain object may contain older policy fields after a sharing
        # transition; it must never decide access.
        store = await PadStore.get_by_id(session, pad_id)
        if not store:
            raise HTTPException(
                status_code=404,
                detail="Pad not found"
            )

        if not await authorize(session, user, store, self.action):
            raise HTTPException(
                status_code=403,
                detail=self._DENIED[self.action],
            )

        pad = await Pad.get_by_id(session, pad_id, fresh_store=store)
        if not pad:
            raise HTTPException(status_code=404, detail="Pad not found")
        return pad, user

# Create dependency instances for pad access
require_pad_access = PadAccess()
require_pad_write = PadAccess(PadAction.WRITE)
require_pad_share = PadAccess(PadAction.SHARE)
require_pad_delete = PadAccess(PadAction.DELETE)
# Historical name: share management (owner, and admins since #63).
require_pad_owner = require_pad_share
