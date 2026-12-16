import asyncio
import logging
import os

logger = logging.getLogger(__name__)

from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from dependencies import UserSession, require_auth, get_optional_coder_api
from coder import CoderAPI

workspace_router = APIRouter()

class WorkspaceState(BaseModel):
    id: str
    state: str
    name: str
    username: str
    base_url: str
    agent: str

@workspace_router.get("/state", response_model=WorkspaceState)
async def get_workspace_state(
    user: UserSession = Depends(require_auth),
    coder_api: CoderAPI | None = Depends(get_optional_coder_api),
):
    """
    Get the current state of the user's Coder workspace.

    Coder is an optional integration, unrelated to the multi-workspace
    API at /api/workspaces (plural). When it is not configured this
    returns 503 with code "workspace_integration_disabled": that is a
    permanent configuration state, not an account problem, and the
    frontend keys on the code to stop retrying/polling and render the
    disabled UI. Do not turn it into a 200/404.
    """

    if coder_api is None:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "workspace_integration_disabled",
                "message": "Workspace management is not configured on this Alcove instance.",
            },
        )

    coder_user: dict = await asyncio.to_thread(coder_api.get_user_by_email, user.email)
    if not coder_user:
        logger.warning("Coder user not found for user %s", user.id)
        raise HTTPException(status_code=404, detail="Coder user not found")
    
    coder_username: str = coder_user.get('username', None)
    if not coder_username:
        logger.warning("Coder username not found for user %s", user.id)
        raise HTTPException(status_code=404, detail="Coder username not found")
    
    workspace: dict = await asyncio.to_thread(coder_api.get_workspace_status_for_user, coder_username)
    if not workspace:
        logger.warning("Coder workspace not found for user %s", user.id)
        raise HTTPException(status_code=404, detail="Coder workspace not found")
    
    latest_build: dict = workspace.get('latest_build', {})
    latest_build_status: str = latest_build.get('status', 'error')
    workspace_name: str = latest_build.get('workspace_name', None)
    workspace_id: str = workspace.get('id', {})
    
    return WorkspaceState(
        state=latest_build_status,
        id=workspace_id,
        name=workspace_name,
        username=coder_username,
        base_url=os.getenv("CODER_URL", ""),
        agent="main"
    )


@workspace_router.post("/start")
async def start_workspace(
    user: UserSession = Depends(require_auth),
    coder_api: CoderAPI | None = Depends(get_optional_coder_api),
):
    """
    Start a workspace for the authenticated user
    """
    
    workspace: WorkspaceState = await get_workspace_state(user, coder_api)

    try:
        response = await asyncio.to_thread(coder_api.start_workspace, workspace.id)
        return JSONResponse(content=response)
    except Exception as e:
        logger.exception("Error starting workspace")
        raise HTTPException(status_code=500, detail=str(e))


@workspace_router.post("/stop")
async def stop_workspace(
    user: UserSession = Depends(require_auth),
    coder_api: CoderAPI | None = Depends(get_optional_coder_api),
):
    """
    Stop a workspace for the authenticated user
    """
    
    workspace: WorkspaceState = await get_workspace_state(user, coder_api)

    try:
        response = await asyncio.to_thread(coder_api.stop_workspace, workspace.id)
        return JSONResponse(content=response)
    except Exception as e:
        logger.exception("Error stopping workspace")
        raise HTTPException(status_code=500, detail=str(e))
