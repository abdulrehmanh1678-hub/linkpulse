"""Application factory. Run with: uvicorn app.main:create_app --factory"""

import json

from fastapi import FastAPI, Response
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from app import __version__
from app.config import Settings
from app.db import init_db, make_engine, make_sessionmaker
from app.ratelimit import SlidingWindowLimiter
from app.routers import api, public
from app.security import KEY_PREFIX, create_api_key, find_api_key

DESCRIPTION = """
Self-hosted URL shortener with click analytics.

Authenticate API calls with the `X-API-Key` header (or `Authorization: Bearer <key>`).
Create a key with `linkpulse create-key "my app"`.
"""


def bootstrap_key(session: Session, raw_key: str) -> None:
    if not raw_key.startswith(KEY_PREFIX) or len(raw_key) < 24:
        raise ValueError(f"BOOTSTRAP_API_KEY must start with '{KEY_PREFIX}' and be at least 24 characters.")
    if find_api_key(session, raw_key) is None:
        create_api_key(session, "bootstrap", raw_key)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = make_engine(settings.database_url)
    init_db(engine)
    sessionmaker = make_sessionmaker(engine)

    if settings.bootstrap_api_key:
        with sessionmaker() as session:
            bootstrap_key(session, settings.bootstrap_api_key)

    app = FastAPI(title="LinkPulse", version=__version__, description=DESCRIPTION)
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = sessionmaker
    app.state.api_limiter = SlidingWindowLimiter(settings.rate_limit_api_per_minute)
    app.state.redirect_limiter = SlidingWindowLimiter(settings.rate_limit_redirect_per_minute)

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_, exc: RequestValidationError) -> Response:
        """FastAPI's own answer repeats the input, and fails on half of an emoji, which JSON allows."""
        problems = [{key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()]
        return Response(json.dumps({"detail": problems}), 422, media_type="application/json")

    app.mount("/static", StaticFiles(directory=public.STATIC_DIR), name="static")
    app.include_router(api.router)
    app.include_router(public.router)
    return app
