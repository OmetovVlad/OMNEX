from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from app.api.dependencies import FilesDep

router = APIRouter()
public_router = APIRouter()
CSP = {"Content-Security-Policy": "default-src 'none'"}


@router.post("/upload")
async def upload(service: FilesDep, request: Request, name: str):
    return await service.upload(name, request.stream())


@router.get("/download/link")
def download_link(service: FilesDep, path: str) -> dict:
    return service.download_link(path)


@public_router.get("/dl/{token}/{filename}")
def download(service: FilesDep, token: str, filename: str):
    path = service.resolve_link(token)
    return FileResponse(path, filename=path.name, headers=CSP)


@router.get("/file")
def file(service: FilesDep, path: str):
    media, ctype = service.media(path)
    return FileResponse(media, media_type=ctype, headers=CSP)
