from fastapi import APIRouter, Query, Response

from app.services import marketplace as service

router = APIRouter(prefix="/marketplace")
router.get("/package/{owner}/{name}")(service.package)
router.post("/theme-assets/{owner}/{name}")(service.restore_theme_assets)


@router.get("/catalog")
def catalog(kind: service.Kind, page: int = Query(default=1, ge=1, le=service.MAX_PAGE)) -> dict:
    return service.catalog(kind, page)


@router.get("/preview/{owner}/{name}")
def preview(
    owner: str, name: str, path: str = Query(min_length=1, max_length=200), ref: str = "HEAD"
) -> Response:
    cached = service.preview(owner, name, path, ref)
    return Response(
        cached[0],
        media_type=cached[1],
        headers={
            "Cache-Control": f"private, max-age={300 if ref == 'HEAD' else 86400}",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'",
        },
    )
