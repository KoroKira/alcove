"""HTTP translation shared by Pad and PadStore writers."""
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.pad_model import PadNoLongerActive, PadStore
from domain.pad import Pad


async def save_active_pad(pad: Pad | PadStore, session: AsyncSession) -> None:
    try:
        await pad.save(session)
    except PadNoLongerActive as exc:
        raise HTTPException(status_code=404, detail="Pad not found") from exc
