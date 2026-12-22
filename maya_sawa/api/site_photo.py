"""The photo behind shared runs: public to read, only the owner replaces or removes it (ty-multiverse-frontend docs/RUN_SHARING.md)."""
import asyncio
import hashlib
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ..core.auth.keycloak import require_manage_users_request
from ..databases.site_photo_db import SitePhotoDatabase

MAX_BYTES = 3 * 1024 * 1024
SLOTS = {"run"}
router = APIRouter(prefix="/site-photo", tags=["site"])


@lru_cache(maxsize=1)
def photos() -> SitePhotoDatabase:
    from ..databases.market_dashboard_db import market_dashboard_db
    return SitePhotoDatabase(market_dashboard_db.engine)


def _slot(slot: str) -> str:
    if slot not in SLOTS:
        raise HTTPException(status_code=404, detail="Unknown photo")
    return slot


def clean_jpeg(data: bytes) -> bytes:
    """A JPEG without its metadata segments: phone photos carry the place they were taken in EXIF."""
    if not data.startswith(b"\xff\xd8\xff"):
        raise ValueError("Photo must be a JPEG")
    kept, at = [b"\xff\xd8"], 2
    while at + 4 <= len(data):
        if data[at] != 0xFF:
            raise ValueError("Unreadable JPEG")
        marker, size = data[at + 1], int.from_bytes(data[at + 2:at + 4], "big")
        if marker == 0xDA:   # the picture itself runs to the end
            return b"".join([*kept, data[at:]])
        if not (0xE1 <= marker <= 0xEF or marker == 0xFE) or marker == 0xEE:   # APP14 says how colours are stored
            kept.append(data[at:at + 2 + size])
        at += 2 + size
    raise ValueError("Unreadable JPEG")


@router.get("/{slot}")
async def get_photo(slot: str, request: Request):
    found = await asyncio.to_thread(photos().read, _slot(slot))
    if not found:
        raise HTTPException(status_code=404, detail="No photo yet")
    tag = f'"{hashlib.sha256(found[0]).hexdigest()[:20]}"'
    headers = {"ETag": tag, "Cache-Control": "public, max-age=60, must-revalidate", "X-Content-Type-Options": "nosniff"}
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=headers)
    return Response(content=found[0], media_type="image/jpeg", headers=headers)


@router.put("/{slot}")
async def put_photo(slot: str, request: Request, _claims: dict = Depends(require_manage_users_request)):
    _slot(slot)
    data = b""
    async for part in request.stream():
        data += part
        if len(data) > MAX_BYTES:
            raise HTTPException(status_code=413, detail="Photo must be 3 MB or smaller")
    try:
        cleaned = clean_jpeg(data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"updatedAt": await asyncio.to_thread(photos().save, slot, cleaned)}


@router.delete("/{slot}")
async def delete_photo(slot: str, _claims: dict = Depends(require_manage_users_request)):
    return {"deleted": await asyncio.to_thread(photos().delete, _slot(slot))}
