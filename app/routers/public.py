"""Public routes: health check, dashboard, QR codes and the redirect itself."""

import html
import io
from pathlib import Path

import segno
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import services
from app.analytics import click_info, client_ip, opens_by_itself
from app.db import get_db
from app.models import Link
from app.ratelimit import enforce

router = APIRouter()

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

DASHBOARD_CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)

_MESSAGES = {
    200: ("A short link", "It opens a limited number of times, so previews don't show where it leads."),
    404: ("Link not found", "This short link doesn't exist or was deleted."),
    410: ("Link unavailable", "This short link has expired or been switched off by its owner."),
}


def _page(status_code: int) -> HTMLResponse:
    title, body = _MESSAGES[status_code]
    content = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)} - LinkPulse</title></head>"
        "<body style='font-family:system-ui,sans-serif;max-width:32rem;margin:15vh auto;padding:0 1rem'>"
        f"<h1>{html.escape(title)}</h1><p>{html.escape(body)}</p></body></html>"
    )
    return HTMLResponse(
        content, status_code=status_code, headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}
    )


def _limit_by_ip(request: Request) -> None:
    settings = request.app.state.settings
    enforce(request.app.state.redirect_limiter, f"ip:{client_ip(request, settings.trust_proxy_headers)}")


@router.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse("/dashboard", status_code=307)


@router.head("/health", include_in_schema=False)
@router.get("/health", tags=["meta"], summary="Health check")
def health(db: Session = Depends(get_db)) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    return {"status": "ok"}


@router.get("/dashboard", include_in_schema=False)
def dashboard() -> HTMLResponse:
    page = (STATIC_DIR / "dashboard.html").read_text(encoding="utf-8")
    return HTMLResponse(
        page,
        headers={
            "Content-Security-Policy": DASHBOARD_CSP,
            "X-Frame-Options": "DENY",
            "Cache-Control": "no-cache",
        },
    )


def _qr_link(db: Session, code: str) -> Link:
    link = services.find_public_link(db, code)
    if link is None:
        raise HTTPException(404, "Link not found.")
    return link


@router.get("/{code}/qr.png", tags=["qr"], summary="QR code (PNG)", dependencies=[Depends(_limit_by_ip)])
def qr_png(
    code: str,
    request: Request,
    scale: int = Query(8, ge=1, le=20),
    db: Session = Depends(get_db),
) -> Response:
    link = _qr_link(db, code)
    buffer = io.BytesIO()
    segno.make(_short_url(request, link), error="m").save(buffer, kind="png", scale=scale, border=2)
    return Response(
        buffer.getvalue(), media_type="image/png", headers={"Cache-Control": "public, max-age=86400"}
    )


@router.get("/{code}/qr.svg", tags=["qr"], summary="QR code (SVG)", dependencies=[Depends(_limit_by_ip)])
def qr_svg(
    code: str,
    request: Request,
    scale: int = Query(8, ge=1, le=20),
    db: Session = Depends(get_db),
) -> Response:
    link = _qr_link(db, code)
    buffer = io.BytesIO()
    segno.make(_short_url(request, link), error="m").save(
        buffer, kind="svg", scale=scale, border=2, xmldecl=False
    )
    return Response(
        buffer.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"}
    )


def _short_url(request: Request, link: Link) -> str:
    return f"{request.app.state.settings.public_base}/{link.code}"


@router.head("/{code}", include_in_schema=False, dependencies=[Depends(_limit_by_ip)])
@router.get("/{code}", tags=["redirect"], summary="Follow a short link", dependencies=[Depends(_limit_by_ip)])
def follow(code: str, request: Request, db: Session = Depends(get_db)) -> Response:
    link = services.find_public_link(db, code)
    if link is None:
        return _page(404)
    if services.link_status(link) != "active":
        return _page(410)
    if request.method == "HEAD" or opens_by_itself(request.headers.get("user-agent")):
        # Nobody clicked, so nothing is counted. A link with a limit does not give its target away for free.
        return _redirect(link) if link.max_clicks is None else _page(200)
    settings = request.app.state.settings
    info = click_info(request, settings.ip_hash_salt, settings.trust_proxy_headers)
    if not services.record_click(db, link, info):
        return _page(410)
    return _redirect(link)


def _redirect(link: Link) -> RedirectResponse:
    # 302 + no-store: browsers must come back to us each time, or clicks would go uncounted.
    return RedirectResponse(link.target_url, status_code=302, headers={"Cache-Control": "no-store"})
