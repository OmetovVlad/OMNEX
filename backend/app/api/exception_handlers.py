from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.exceptions import AppError, Conflict, InvalidInput, NotFound, StorageFailure


def register_exception_handlers(app: FastAPI) -> None:
    def handler(status: int):
        async def respond(request: Request, exc: AppError) -> JSONResponse:
            return JSONResponse({"detail": str(exc)}, status_code=status)

        return respond

    for error, status in ((InvalidInput, 400), (NotFound, 404), (Conflict, 409), (StorageFailure, 500)):
        app.add_exception_handler(error, handler(status))
