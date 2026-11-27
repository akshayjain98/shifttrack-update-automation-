from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select

from app.api.v1.endpoints import health
from app.api.v1.router import api_router
from app.automation.errors import AutomationError
from app.core.config import get_settings
from app.core.database import BrowserBusyError, db_session
from app.core.logging import configure_logging
from app.core.security import CSRF_HEADER, hash_password
from app.models import User
from app.services.automation_service import AutomationService
from app.services.automation_service_errors import ConflictError

log = logging.getLogger("app")


def seed_admin() -> None:
    cfg = get_settings()
    with db_session() as db:
        if db.execute(select(User).limit(1)).first():
            return
        pw = cfg.admin_password.get_secret_value()
        if len(pw) < 12 or pw.startswith("CHANGE_ME"):
            raise RuntimeError("Set ADMIN_PASSWORD (at least 12 characters) in .env to create the dashboard user")
        db.add(User(username=cfg.admin_username, password_hash=hash_password(pw)))
        db.commit()
        log.info("Created dashboard user '%s'", cfg.admin_username)


def seed_default_account() -> None:
    """First start after an upgrade/fresh install: SHIFTTRACK_USERNAME/PASSWORD become the default account."""
    from app.repositories.account_repository import AccountRepository

    cfg = get_settings()
    if not cfg.shifttrack_configured:
        return
    with db_session() as db:
        repo = AccountRepository(db)
        if repo.list():
            return
        repo.create(label="Default", username=cfg.shifttrack_username,
                    password=cfg.shifttrack_password.get_secret_value())
        db.commit()
        log.info("Created the default ShiftTrack account from .env")


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ANN201
    cfg = get_settings()  # validates configuration; fails fast on bad .env
    configure_logging(cfg.log_level, cfg.secret_values())
    for d in (cfg.screenshots_dir, cfg.browser_dir):
        d.mkdir(parents=True, exist_ok=True)
    seed_admin()
    seed_default_account()
    with db_session() as db:
        n = AutomationService(cfg).recover_stale(db)
        if n:
            log.warning("Marked %d interrupted execution(s) as failed", n)
    log.info("Backend ready (env=%s, tz=%s, auto_submit=%s)", cfg.app_env, cfg.app_timezone, cfg.auto_submit)
    yield


def create_app() -> FastAPI:
    cfg = get_settings()
    app = FastAPI(
        title="ShiftTrack Daily Update Automation",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if cfg.app_env != "production" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if cfg.app_env != "production" else None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", CSRF_HEADER, "Authorization", "X-Account-Id"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # noqa: ANN001, ANN202
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(ConflictError)
    async def _conflict(_: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @app.exception_handler(BrowserBusyError)
    async def _busy(_: Request, exc: BrowserBusyError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @app.exception_handler(LookupError)
    async def _notfound(_: Request, exc: LookupError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": str(exc).strip("'\"")})

    @app.exception_handler(ValueError)
    async def _value(_: Request, exc: ValueError) -> JSONResponse:
        if isinstance(exc, PydanticValidationError):
            errs = [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()][:20]
            return JSONResponse(status_code=422, content={"detail": errs})
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(AutomationError)
    async def _automation(_: Request, exc: AutomationError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": str(exc)})

    app.include_router(health.router)                 # GET /health
    app.include_router(api_router, prefix="/api/v1")  # GET /api/v1/health, ...
    return app


app = create_app()
