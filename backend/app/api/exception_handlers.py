from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core import exceptions as errors

STATUS_CODES = {
    errors.InvalidInput: 400,
    errors.Unauthorized: 401,
    errors.AccessDenied: 403,
    errors.NotFound: 404,
    errors.Conflict: 409,
    errors.Expired: 410,
    errors.SizeExceeded: 413,
    errors.RateLimited: 429,
    errors.StorageFailure: 500,
    errors.IntegrationFailure: 500,
    errors.InvalidContent: 422,
    errors.SetupRequired: 428,
    errors.UpstreamFailure: 502,
    errors.Unavailable: 503,
    errors.IntegrationTimeout: 504,
}


def register_exception_handlers(app: FastAPI) -> None:
    def handler(status: int):
        async def respond(request: Request, exc: errors.AppError) -> JSONResponse:
            return JSONResponse({"detail": str(exc)}, status_code=status)

        return respond

    for error, status in STATUS_CODES.items():
        app.add_exception_handler(error, handler(status))
