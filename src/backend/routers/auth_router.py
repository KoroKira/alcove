import secrets
import httpx
import logging
from fastapi import APIRouter, Request, HTTPException, Depends
from fastapi.responses import RedirectResponse, FileResponse, JSONResponse
import os
from typing import Optional
import time

logger = logging.getLogger(__name__)

from config import (FRONTEND_URL, STATIC_DIR, PAD_DEV_MODE, ALCOVE_DEMO_MODE)
from dependencies import get_session_domain
from dependencies import optional_auth, require_admin, UserSession
from domain.session import (
    SUPPORTED_UI_LOCALES,
    Session,
    code_challenge_s256,
    generate_code_verifier,
)
from database.database import async_session
from domain.user import User

DEV_USER_ID = "00000000-0000-0000-0000-000000000001"
DEV_USER_INFO = {
    "sub": DEV_USER_ID,
    "preferred_username": "local",
    "email": "local@localhost",
    "name": "Local User",
    "email_verified": True,
}

auth_router = APIRouter()

async def _ensure_scratch_pad(user_id_str: str) -> None:
    """Create the Scratch pad for this user if one doesn't already exist.

    Best-effort at login: a failure here must never block sign-in,
    because quick capture re-ensures through POST /api/pad/scratch.
    The shared service keeps login, callback and that endpoint in
    agreement (one markdown document in the default workspace,
    serialised per owner) instead of each path minting its own shape.
    """
    from uuid import UUID
    from application.scratch import ensure_scratch_pad
    try:
        owner_id = UUID(user_id_str)
        async with async_session() as db_session:
            # Login discards the pad: never load the Scratch content
            # (it grows with every capture) just to throw it away.
            await ensure_scratch_pad(db_session, owner_id, load_data=False)
    except Exception as e:
        logger.warning("Could not ensure scratch pad for %s: %s", user_id_str, e)

@auth_router.get("/login")
async def login(
    request: Request,
    session_domain: Session = Depends(get_session_domain),
    kc_idp_hint: str = None,
    popup: str = None,
    lang: str = None
):
    # App UI language, propagated to Keycloak as ui_locales so the login
    # page matches the app. Validated against the app locale set; absent
    # or invalid keeps the previous behaviour (no ui_locales parameter,
    # Keycloak falls back to the browser language / realm default fr).
    ui_locales = lang if lang in SUPPORTED_UI_LOCALES else None
    if PAD_DEV_MODE:
        session_id = secrets.token_urlsafe(32)
        dev_session = {
            "dev_session": True,
            "sub": DEV_USER_ID,
            "username": DEV_USER_INFO["preferred_username"],
            "email": DEV_USER_INFO["email"],
            "name": DEV_USER_INFO["name"],
        }
        await session_domain.set(session_id, dev_session, 86400 * 30)
        async with async_session() as db_session:
            try:
                await User.ensure_exists(db_session, DEV_USER_INFO)
                await db_session.commit()
            except Exception as e:
                if "duplicate key" not in str(e) and "already exists" not in str(e):
                    raise
        if not ALCOVE_DEMO_MODE:
            await _ensure_scratch_pad(DEV_USER_ID)
        response = RedirectResponse('/')
        # Match main.py's pending_pad_id cookie: set Secure whenever we're served
        # over HTTPS (e.g. a Tailscale-fronted deployment). Without this, iOS
        # Safari's ITP can drop the session cookie on HTTPS origins, killing
        # auth on subsequent XHRs — the exact "iPhone doesn't save" symptom.
        _secure = bool(FRONTEND_URL and FRONTEND_URL.startswith("https://"))
        response.set_cookie('session_id', session_id, httponly=True, samesite='lax', secure=_secure)
        return response

    session_id = secrets.token_urlsafe(32)
    state_nonce = secrets.token_urlsafe(32)
    # PKCE S256 + OIDC nonce (issue #257): verifier and nonce stay in the
    # one-time server-side state record; only the challenge and the nonce
    # travel in the authorization URL.
    code_verifier = generate_code_verifier()
    oidc_nonce = secrets.token_urlsafe(32)
    return_mode = "popup" if popup == "1" else "default"
    if not await session_domain.set_oauth_state(
        state_nonce, session_id, return_mode, code_verifier, oidc_nonce
    ):
        raise HTTPException(status_code=500, detail="Could not start authentication")

    auth_url = session_domain.get_auth_url(
        state_nonce, code_challenge_s256(code_verifier), oidc_nonce,
        ui_locales=ui_locales,
    )

    if kc_idp_hint:
        from urllib.parse import quote
        auth_url = f"{auth_url}&kc_idp_hint={quote(kc_idp_hint, safe='')}"

    response = RedirectResponse(auth_url)
    response.set_cookie('session_id', session_id, httponly=True, samesite='lax',
                        secure=True, max_age=600, path='/')

    return response

@auth_router.get("/callback")
async def callback(
    request: Request, 
    code: str, 
    state: str,
    session_domain: Session = Depends(get_session_domain)
):
    pending = await session_domain.consume_oauth_state(state)
    if (
        not pending
        or not pending.get("session_id")
        or not pending.get("code_verifier")
        or not pending.get("nonce")
    ):
        # A browser callback is a navigation, so returning FastAPI's raw JSON
        # error leaves users with no way to recover. Send them back to the app
        # with a non-sensitive, actionable message; a new login will issue a
        # fresh one-time state value.
        return RedirectResponse("/?auth_error=state", status_code=303)
    session_id = pending["session_id"]
    return_mode = pending.get("return_mode", "default")
    
    # Exchange code for token
    async with httpx.AsyncClient(timeout=10) as client:
        token_response = await client.post(
            session_domain.get_token_url(),
            data={
                'grant_type': 'authorization_code',
                'client_id': session_domain.oidc_config['client_id'],
                'client_secret': session_domain.oidc_config['client_secret'],
                'code': code,
                'redirect_uri': session_domain.oidc_config['redirect_uri'],
                # PKCE: proves this callback is the attempt that minted
                # the challenge sent to Keycloak (issue #257).
                'code_verifier': pending["code_verifier"],
            }
        )

        if token_response.status_code != 200:
            raise HTTPException(status_code=400, detail="Auth failed")

        token_data = token_response.json()

        # OIDC nonce: the ID token must answer this exact login attempt.
        if not await session_domain.verify_id_token_nonce_async(
            token_data.get('id_token', ''), pending["nonce"]
        ):
            logger.warning("OIDC callback rejected: ID token nonce check failed")
            return RedirectResponse("/?auth_error=state", status_code=303)
        expiry = token_data['refresh_expires_in']
        
        # Store the token data in Redis
        success = await session_domain.set(session_id, token_data, expiry)
        if not success:
            raise HTTPException(status_code=500, detail="Failed to store session")
            
        # Track the login event
        await session_domain.track_event(session_id, 'login')
        
        access_token = token_data['access_token']
        user_info = (await UserSession.create(access_token, token_data, session_domain)).token_data
        
        # Ensure user exists in database (only during login)
        async with async_session() as db_session:
            try:
                await User.ensure_exists(db_session, user_info)
            except Exception as e:
                # Handle duplicate key violations gracefully - this means user already exists
                if "duplicate key value violates unique constraint" in str(e) or "already exists" in str(e):
                    logger.debug("User %s already exists (race condition handled)", user_info.get('sub'))
                else:
                    raise e

        if not ALCOVE_DEMO_MODE and user_info.get('sub'):
            await _ensure_scratch_pad(user_info['sub'])

    if return_mode == "popup":
        response = FileResponse(os.path.join(STATIC_DIR, "auth/popup-close.html"))
    else:
        response = RedirectResponse('/')
    response.set_cookie(
        'session_id', session_id, httponly=True, samesite='lax', secure=True,
        max_age=expiry, path='/',
    )
    return response
    
@auth_router.post("/logout")
async def logout(request: Request, session_domain: Session = Depends(get_session_domain)):
    session_id = request.cookies.get('session_id')
    
    if not session_id:
        return RedirectResponse('/')
    
    session_data = await session_domain.get(session_id)
    if not session_data:
        return RedirectResponse('/')
    
    id_token = session_data.get('id_token', '')
    
    # Track logout event before deleting session
    await session_domain.track_event(session_id, 'logout')
    
    # Delete the session from Redis
    success = await session_domain.delete(session_id)
    if not success:
        logger.warning("Failed to delete session")
    
    if PAD_DEV_MODE:
        full_logout_url = FRONTEND_URL or "/"
    else:
        from urllib.parse import urlencode
        logout_url = f"{session_domain.oidc_config['server_url']}/realms/{session_domain.oidc_config['realm']}/protocol/openid-connect/logout"
        full_logout_url = f"{logout_url}?{urlencode({'id_token_hint': id_token, 'post_logout_redirect_uri': FRONTEND_URL})}"
    
    # Create a response with the logout URL and clear the session cookie
    response = JSONResponse({"status": "success", "logout_url": full_logout_url})
    response.delete_cookie(
        key="session_id",
        path="/",
        secure=bool(FRONTEND_URL and FRONTEND_URL.startswith("https://")),
        httponly=True,
        samesite="lax"
    )
    
    return response


@auth_router.get("/account")
async def account_console(_: UserSession = Depends(optional_auth), session_domain: Session = Depends(get_session_domain)):
    """Open Keycloak's self-service profile/password/session console."""
    if _ is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if PAD_DEV_MODE:
        return RedirectResponse("/")
    url = (
        f"{session_domain.oidc_config['server_url']}/realms/"
        f"{session_domain.oidc_config['realm']}/account/"
    )
    return RedirectResponse(url)


@auth_router.get("/admin")
async def admin_console(_: UserSession = Depends(require_admin), session_domain: Session = Depends(get_session_domain)):
    """Open the realm-scoped Keycloak administration console."""
    if PAD_DEV_MODE:
        return RedirectResponse("/")
    url = (
        f"{session_domain.oidc_config['server_url']}/admin/"
        f"{session_domain.oidc_config['realm']}/console/"
    )
    return RedirectResponse(url)

@auth_router.get("/status")
async def auth_status(
    user_session: Optional[UserSession] = Depends(optional_auth)
):
    """Check if the user is authenticated and return session information"""
    if not user_session:
        return JSONResponse({
            "authenticated": False,
            "message": "Not authenticated"
        })
    
    try:
        expires_in = user_session.token_data.get('exp') - time.time()
                
        return JSONResponse({
            "authenticated": True,
            "user": {
                "id": str(user_session.id),
                "username": user_session.username,
                "email": user_session.email,
                "name": user_session.name,
                "isAdmin": user_session.is_admin,
            },
            "expires_in": expires_in
        })
    except Exception as e:
        return JSONResponse({
            "authenticated": False,
            "message": f"Error processing session: {str(e)}"
        })

@auth_router.post("/refresh")
async def refresh_session(request: Request, session_domain: Session = Depends(get_session_domain)):
    """Refresh the current session's access token"""
    session_id = request.cookies.get('session_id')
    if not session_id:
        raise HTTPException(status_code=401, detail="No session found")
    
    session_data = await session_domain.get(session_id)
    if not session_data:
        raise HTTPException(status_code=401, detail="Invalid session")
    
    # Try to refresh the token
    success, new_token_data = await session_domain.refresh_token(session_id, session_data)
    if not success:
        raise HTTPException(status_code=401, detail="Failed to refresh session")
    
    # Return the new expiry time
    return JSONResponse({
        "expires_in": new_token_data.get('expires_in'),
        "authenticated": True
    })
