"""MEDNEXUS v2 FastAPI modular monolith entrypoint."""

from __future__ import annotations

import hmac
import re
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.contracts.schemas import CONTRACT_VERSION, HealthResponse
from app.db.session import check_database_connection
from app.errors import register_exception_handlers
from app.modules.audit.router import router as audit_router
from app.modules.auth.router import router as auth_router
from app.modules.facilities.router import router as facilities_router
from app.modules.inventory.router import inventory_router, medicines_router
from app.modules.matching.router import router as matching_router
from app.modules.shortages.router import router as shortages_router
from app.modules.simulator.router import router as simulator_router
from app.modules.summaries.router import router as summaries_router
from app.modules.transfers.router import router as transfers_router


def create_app() -> FastAPI:
    settings = get_settings()
    is_prod = settings.app_env.lower() == "production"

    app = FastAPI(
        title="MEDNEXUS Supply Coordination API",
        version=CONTRACT_VERSION,
        description=(
            "Verified inventory -> deterministic intelligence -> human-authorised action. "
            "Simulated healthcare supply network prototype."
        ),
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-CSRF-Token"],
    )

    request_id_pattern = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
    unsafe_methods = {"POST", "PUT", "PATCH", "DELETE"}

    @app.middleware("http")
    async def attach_security_and_request_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        incoming_id = request.headers.get("X-Request-ID", "").strip()
        request_id = incoming_id if request_id_pattern.match(incoming_id) else str(uuid.uuid4())
        request.state.request_id = request_id

        # Enforce double-submit CSRF verification for cookie-authenticated mutating requests
        if (
            request.method in unsafe_methods
            and request.url.path.startswith(settings.api_prefix)
            and request.url.path != f"{settings.api_prefix}/auth/login"
            and not request.headers.get("Authorization", "").lower().startswith("bearer ")
            and (
                "mednexus_access" in request.cookies
                or "mednexus_refresh" in request.cookies
            )
        ):
            csrf_cookie = request.cookies.get("mednexus_csrf", "")
            csrf_header = request.headers.get("X-CSRF-Token", "")
            if not csrf_cookie or not csrf_header or not hmac.compare_digest(
                csrf_cookie, csrf_header
            ):
                resp = JSONResponse(
                    status_code=403,
                    content={
                        "error": {
                            "code": "CSRF_VALIDATION_FAILED",
                            "message": "Missing or invalid CSRF token.",
                            "details": None,
                            "request_id": request_id,
                        }
                    },
                )
                resp.headers["X-Request-ID"] = request_id
                resp.headers["X-Content-Type-Options"] = "nosniff"
                resp.headers["X-Frame-Options"] = "DENY"
                resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                return resp

        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if request.url.path.startswith(f"{settings.api_prefix}/auth"):
            response.headers["Cache-Control"] = "no-store"
        return response

    register_exception_handlers(app)

    @app.get(f"{settings.api_prefix}/health", response_model=HealthResponse, tags=["System"])
    def health(response: Response) -> HealthResponse:
        db_ok = check_database_connection()
        if not db_ok:
            response.status_code = 503
        return HealthResponse(
            status="ok" if db_ok else "degraded",
            database="connected" if db_ok else "unavailable",
            api_version=CONTRACT_VERSION,
            simulated_data=True,
            ai_mode=settings.ai_mode,
        )

    app.include_router(auth_router, prefix=settings.api_prefix)
    app.include_router(facilities_router, prefix=settings.api_prefix)
    app.include_router(medicines_router, prefix=settings.api_prefix)
    app.include_router(inventory_router, prefix=settings.api_prefix)
    app.include_router(shortages_router, prefix=settings.api_prefix)
    app.include_router(matching_router, prefix=settings.api_prefix)
    app.include_router(simulator_router, prefix=settings.api_prefix)
    app.include_router(transfers_router, prefix=settings.api_prefix)
    app.include_router(summaries_router, prefix=settings.api_prefix)
    app.include_router(audit_router, prefix=settings.api_prefix)

    return app


app = create_app()
