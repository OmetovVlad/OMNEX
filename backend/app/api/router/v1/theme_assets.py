from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.services import theme_assets as service

router = APIRouter(prefix="/theme-assets")


@router.get("/{owner}/{name}/{commit}/{file}")
def font(owner: str, name: str, commit: str, file: str) -> FileResponse:
    path = service.font(owner, name, commit, file)
    return FileResponse(
        path,
        media_type="font/woff2",
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "Content-Security-Policy": "default-src 'none'",
            "Cross-Origin-Resource-Policy": "same-origin",
        },
    )
