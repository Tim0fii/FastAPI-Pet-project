"""RFC 7807 Problem Details error format shared by all services."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from http import HTTPStatus
from typing import Any, cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from shop_common.logging import get_logger, request_id_ctx

PROBLEM_CONTENT_TYPE = "application/problem+json"
_Handler = Callable[[Request, Exception], Awaitable[JSONResponse]]
log = get_logger("shop.errors")


class Problem(BaseModel):
    """OpenAPI schema for error responses."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    request_id: str | None = None
    errors: list[dict[str, Any]] | None = None


class AppError(Exception):
    """Domain error that maps directly onto a Problem Details response."""

    status_code: int = 400
    title: str = "Bad Request"
    type_: str = "about:blank"

    def __init__(self, detail: str | None = None, *, headers: dict[str, str] | None = None):
        super().__init__(detail or self.title)
        self.detail = detail
        self.headers = headers


class NotFoundError(AppError):
    status_code = 404
    title = "Not Found"


class ConflictError(AppError):
    status_code = 409
    title = "Conflict"


class UnauthorizedError(AppError):
    status_code = 401
    title = "Unauthorized"

    def __init__(self, detail: str | None = None) -> None:
        super().__init__(detail, headers={"WWW-Authenticate": "Bearer"})


class ForbiddenError(AppError):
    status_code = 403
    title = "Forbidden"


class UnprocessableError(AppError):
    status_code = 422
    title = "Unprocessable Content"


class TooManyRequestsError(AppError):
    status_code = 429
    title = "Too Many Requests"

    def __init__(self, retry_after: int) -> None:
        super().__init__(
            "Rate limit exceeded, retry later", headers={"Retry-After": str(retry_after)}
        )


class UpstreamError(AppError):
    status_code = 502
    title = "Bad Gateway"


def problem_response(
    request: Request,
    status: int,
    *,
    title: str | None = None,
    detail: str | None = None,
    type_: str = "about:blank",
    errors: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    problem = Problem(
        type=type_,
        title=title or HTTPStatus(status).phrase,
        status=status,
        detail=detail,
        instance=request.url.path,
        request_id=request_id_ctx.get(),
        errors=errors,
    )
    return JSONResponse(
        problem.model_dump(exclude_none=True),
        status_code=status,
        media_type=PROBLEM_CONTENT_TYPE,
        headers=headers,
    )


async def _app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return problem_response(
        request,
        exc.status_code,
        title=exc.title,
        detail=exc.detail,
        type_=exc.type_,
        headers=exc.headers,
    )


async def _http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, str) else None
    return problem_response(
        request, exc.status_code, detail=detail, headers=getattr(exc, "headers", None)
    )


async def _validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {"loc": list(err.get("loc", ())), "msg": err.get("msg"), "type": err.get("type")}
        for err in exc.errors()
    ]
    return problem_response(
        request,
        422,
        title="Validation Error",
        detail="Request validation failed",
        errors=errors,
    )


async def _unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled_error", exc_info=exc)
    return problem_response(request, 500, detail="Internal server error")


def install_error_handlers(app: FastAPI) -> None:
    # Starlette types handlers as taking ``Exception``; it dispatches by class, so the
    # narrower signatures are safe.
    app.add_exception_handler(AppError, cast(_Handler, _app_error_handler))
    app.add_exception_handler(StarletteHTTPException, cast(_Handler, _http_error_handler))
    app.add_exception_handler(RequestValidationError, cast(_Handler, _validation_error_handler))
    app.add_exception_handler(Exception, _unhandled_error_handler)


PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    code: {"model": Problem, "content": {PROBLEM_CONTENT_TYPE: {}}}
    for code in (400, 401, 403, 404, 409, 413, 422, 429, 500)
}
