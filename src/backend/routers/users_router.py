from routers import list_page
import os
import json
from uuid import UUID

import posthog
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from cache import RedisClient
from config import get_jwks_client, OIDC_CLIENT_ID, FRONTEND_URL
from dependencies import UserSession, get_session_domain, require_admin, require_auth
from database.database import get_session
from database.models.user_model import UserStore
from database.models.pad_model import PadStore
from domain.user import User
from domain.pad import Pad
from application.authorization import authorize_read
from domain.folder_names import normalize_folder_names

users_router = APIRouter()


class FolderCreate(BaseModel):
    name: str


class FolderRename(BaseModel):
    folder: str
    name: str


class FolderDelete(BaseModel):
    folder: str


class FolderConceptSettingsIn(BaseModel):
    folder: str
    enabled: bool


@users_router.get("/me")
async def get_user_info(
    request: Request,
    response: Response,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    slim: bool = False,
):
    """Get the current user's information and their pads.

    ``?slim=1`` is the paginated-boot form (2026-12-20): identity,
    folders and only the pads the shell itself needs before any
    page loads -- the scratch pad and the last selected pad (the
    pending-pad cookie above has already folded a shared pad into
    the latter). The library itself pages through GET /pad/index
    with counters from GET /pad/library-summary, so boot transfer
    no longer grows with the library (54.7 MB at 100k pads before).
    The default form is unchanged for existing clients.
    """
    
    # Get the user from database to access last_selected_pad
    user_obj = await User.get_by_id(session, user.id)
    
    # Check for pending pad cookie
    pending_pad_id = request.cookies.get("pending_pad_id")
    if pending_pad_id:
        try:
            pad_id = UUID(pending_pad_id)
            store = await PadStore.get_by_id(session, pad_id)
            if store and await authorize_read(session, user, store):
                pad = await Pad.get_by_id(session, pad_id, fresh_store=store)
            else:
                pad = None

            if pad:
                # Convert all UUIDs to strings for comparison
                open_pads_str = [str(pid) for pid in user_obj._store.open_pads]
                if str(pad_id) not in open_pads_str:
                    user_obj._store.open_pads = [UUID(pid) for pid in open_pads_str] + [pad_id]
                    await user_obj.save(session)
                
                # Update last selected pad
                await user_obj.set_last_selected_pad(session, pad_id)
            
        except (ValueError, Exception) as e:
            print(f"Error processing pending pad: {e}")
        finally:
            # Always clear the cookie with same settings as when setting it
            response.delete_cookie(
                key="pending_pad_id",
                secure=True,
                httponly=False,
                samesite="lax"
            )
    
    # Create token data dictionary from UserSession properties
    token_data = {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "email_verified": user.email_verified,
        "name": user.name,
        "given_name": user.given_name,
        "family_name": user.family_name,
        "roles": user.roles
    }
    
    if slim:
        from sqlalchemy import select as _select
        from application.pads import PadQueryService

        wanted = []
        if user_obj and user_obj.last_selected_pad:
            wanted.append(user_obj.last_selected_pad)
        scratch_ids = list((await session.execute(
            _select(PadStore.id).where(
                PadStore.owner_id == user.id,
                PadStore.is_scratch.is_(True),
                PadStore.deleted_at.is_(None),
            ).limit(5)
        )).scalars().all())
        for pad_id in scratch_ids:
            if pad_id not in wanted:
                wanted.append(pad_id)
        page = await PadQueryService(session).list_pads_page(
            user.id, pad_ids=wanted, limit=max(1, len(wanted)),
        ) if wanted else {"items": []}
        pads = page["items"]
    else:
        # Get user's pad metadata
        pads = await User.get_open_pads(session, user.id)
    
    folder_data = folder_page(user_obj._store.folders if user_obj and user_obj._store else [],
                              user.id, 100 if slim else None)
    user_data = {
        **token_data,
        "pads": pads,
        "folders": folder_data["folders"],
        "folders_total": folder_data["total"],
        "folders_has_more": folder_data["has_more"],
        "folders_next_cursor": folder_data["next_cursor"],
        "last_selected_pad": str(user_obj.last_selected_pad) if user_obj and user_obj.last_selected_pad else None
    }
    
    if os.getenv("VITE_PUBLIC_POSTHOG_KEY"):
        telemetry = user_data.copy()
        telemetry["$current_url"] = FRONTEND_URL
        posthog.set(distinct_id=user.id, properties=telemetry)
    
    return user_data


def folder_page(raw, user_id, limit=None, cursor=None):
    scope = f"folders/{user_id}"
    start, _ = list_page.decode(cursor, scope, limit, folders=True)
    names = normalize_folder_names(raw)
    end = start + limit if limit else len(names)
    token = list_page.encode(scope, end) if end < len(names) else None
    return list_page.page("folders", names[start:end], len(names), token)


@users_router.get("/folders")
async def list_folders(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    limit: list_page.Limit = None,
    cursor: str | None = None,
):
    store = await UserStore.get_by_id(session, user.id)
    if not store:
        raise HTTPException(404, "User not found")
    return folder_page(store.folders, user.id, limit, cursor)


@users_router.post("/folders")
async def create_folder(
    body: FolderCreate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Create a persistent library folder, including an empty one."""
    name = " ".join(body.name.strip().split())[:80]
    if not name:
        raise HTTPException(400, "Folder name is required")
    store = await UserStore.get_by_id(session, user.id)
    if not store:
        raise HTTPException(404, "User not found")
    folders = normalize_folder_names(store.folders)
    existing = next((value for value in folders if value.casefold() == name.casefold()), None)
    if existing:
        return {"folders": folders, "folder": existing, "created": False}
    folders.append(name)
    folders.sort(key=str.casefold)
    await session.execute(sa_update(UserStore).where(UserStore.id == user.id).values(folders=folders))
    await session.commit()
    return {"folders": folders, "folder": name, "created": True}


@users_router.put("/folders")
async def rename_folder_endpoint(
    body: FolderRename,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Rename one of the caller's folders everywhere it is referenced.

    Pads (trashed included), the persisted folder list, folder members
    and folder share links move together, so inherited access follows
    the new name. Renaming onto an existing folder is a 409, never a
    silent merge. The folder name travels in the body, not the path, so
    names containing "/" rename like any other.
    """
    from application.errors import ApplicationError
    from application.principal import principal_from_session
    from application.trash_folders import rename_folder

    try:
        return await rename_folder(
            session, principal_from_session(user), body.folder, body.name
        )
    except ApplicationError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message)


@users_router.delete("/folders")
async def delete_folder_endpoint(
    body: FolderDelete,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Delete one of the caller's folders; its pads move to the root.

    Pads are never deleted here. Folder members and folder share links
    are revoked because they targeted this folder; direct per-pad
    grants are untouched.
    """
    from application.errors import ApplicationError
    from application.principal import principal_from_session
    from application.trash_folders import delete_folder

    try:
        return await delete_folder(session, principal_from_session(user), body.folder)
    except ApplicationError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message)


@users_router.get("/folders/concept-settings")
async def get_folder_concept_settings(
    folder: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """This caller's own concept-graph opt-in for one of their folders
    (#498). Default, for any folder -- existing or not yet created --
    is disabled; the folder need not exist yet (toggling ahead of
    creating it is harmless, see ``application.folder_concepts``)."""
    from application.errors import ApplicationError
    from application.folder_concepts import get_folder_concept_setting

    try:
        return await get_folder_concept_setting(session, user.id, folder)
    except ApplicationError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message)


@users_router.put("/folders/concept-settings")
async def put_folder_concept_settings(
    body: FolderConceptSettingsIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Turn the per-folder concept graph on/off (#498). Own folders
    only: this never touches another user's setting, even for a
    folder name they also happen to use."""
    from application.errors import ApplicationError
    from application.folder_concepts import set_folder_concept_setting

    try:
        return await set_folder_concept_setting(
            session, user.id, body.folder, body.enabled
        )
    except ApplicationError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message)


@users_router.get("/online")
async def get_online_users(
    _: bool = Depends(require_admin),
):
    """Get all online users with their information (admin only)"""
    try:
        client = await RedisClient.get_instance()
        
        # Get all session keys
        session_keys = await client.keys("session:*")
        
        # Extract user IDs from sessions and fetch user data
        online_users = []
        jwks_client = get_jwks_client()

        for key in session_keys:
            try:
                # Get session data
                session_data_raw = await client.get(key)
                if not session_data_raw:
                    continue
                    
                # Parse session data
                session_json = json.loads(session_data_raw)
                
                # Extract user ID from token
                token_data = session_json.get('access_token')
                if not token_data:
                    continue
                    
                # Decode JWT token to get user ID
                signing_key = jwks_client.get_signing_key_from_jwt(token_data)
                decoded = jwt.decode(
                    token_data,
                    signing_key.key,
                    algorithms=["RS256"],
                    audience=OIDC_CLIENT_ID,
                )
                
                # Get user ID from token
                user_id = UUID(decoded.get('sub'))
                
                # This endpoint is partially implemented - would need to fetch user data
                raise NotImplementedError("/online Not implemented")
                
            except json.JSONDecodeError as e:
                print(f"Error parsing session data: {str(e)}")
                continue
            except jwt.PyJWTError as e:
                print(f"Error decoding JWT: {str(e)}")
                continue
            except Exception as e:
                print(f"Error processing session {key}: {str(e)}")
                continue
        
        return {"online_users": online_users, "count": len(online_users)}
        
    except Exception as e:
        print(f"Error getting online users: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to retrieve online users")

@users_router.delete("/close/{pad_id}")
async def close_pad(
    pad_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session)
):
    """Remove a pad from the user's open_pads list"""
    try:
        # Get the user
        user_obj = await User.get_by_id(session, user.id)
        if not user_obj:
            raise HTTPException(
                status_code=404,
                detail="User not found"
            )
        await user_obj.remove_open_pad(session, pad_id)
        
        return {"success": True, "message": "Pad removed from open pads"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to remove pad from open pads: {str(e)}"
        )


class AccountErasureRequest(BaseModel):
    # Strong confirmation: the account email, typed in full. Anything
    # else is a 400 and nothing is touched.
    confirmation: str


@users_router.get("/me/erasure-preview")
async def account_erasure_preview(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """What deleting this account would erase vs transfer (#259)."""
    from application.account_erasure import AccountNotFound, erasure_preview

    try:
        return await erasure_preview(session, UUID(str(user.id)))
    except AccountNotFound:
        raise HTTPException(404, "User not found")


@users_router.delete("/me")
async def delete_my_account(
    body: AccountErasureRequest,
    request: Request,
    response: Response,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    session_domain=Depends(get_session_domain),
):
    """Erase this account and its data, end to end (#259).

    Shared pads/workspaces transfer to the strongest remaining member;
    personal data is hard-deleted in one transaction. The Keycloak
    identity is removed after the database commit: if that step fails
    or is not configured, the response says so explicitly
    (``keycloak_deleted: false``) instead of claiming a clean erasure,
    and the operator procedure in docs/ACCOUNT_ERASURE.md applies.
    """
    from application.account_erasure import AccountNotFound, erase_account
    from services.keycloak_admin import (
        KeycloakAdminError,
        KeycloakAdminNotConfigured,
        delete_user as keycloak_delete_user,
    )

    store = await UserStore.get_by_id(session, UUID(str(user.id)))
    if not store:
        raise HTTPException(404, "User not found")
    if body.confirmation.strip().casefold() != (store.email or "").casefold():
        raise HTTPException(
            400, "Confirmation must be the account email, typed in full")
    try:
        report = await erase_account(session, UUID(str(user.id)))
    except AccountNotFound:
        raise HTTPException(404, "User not found")
    await session.commit()

    keycloak_deleted = False
    try:
        await keycloak_delete_user(str(user.id))
        keycloak_deleted = True
    except KeycloakAdminNotConfigured:
        keycloak_deleted = False
    except KeycloakAdminError:
        keycloak_deleted = False

    session_id = request.cookies.get("session_id")
    if session_id:
        try:
            await session_domain.delete(session_id)
        except Exception as exc:  # session TTL + Keycloak removal bound it
            print(f"erasure: session cleanup failed: {exc}")
    response.delete_cookie(
        key="session_id", path="/", secure=True, httponly=True,
        samesite="lax")
    return {"status": "erased", "keycloak_deleted": keycloak_deleted,
            **report}
