import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

logger = logging.getLogger("invoicepilot")


def _error(status: int, message: str, details=None) -> JSONResponse:
    body = {"error": {"message": message}}
    if details is not None:
        body["error"]["details"] = details
    return JSONResponse(status_code=status, content=body)


def register_error_handlers(app: FastAPI) -> None:
    """Return one consistent error shape and never leak internal details."""

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        return _error(exc.status_code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        # Leave out the submitted values, which may contain passwords or invoice data.
        details = [{"field": list(e["loc"]), "message": e["msg"]} for e in exc.errors()]
        return _error(422, "Invalid request", details)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(_: Request, exc: SQLAlchemyError):
        logger.error("Database error: %s", type(exc).__name__)
        return _error(503, "Database is unavailable or the operation failed")
