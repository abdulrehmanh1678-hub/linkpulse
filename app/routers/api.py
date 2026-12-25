"""Authenticated JSON API for managing links and reading their stats."""

import csv
import io

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app import services
from app.config import Settings
from app.db import get_db
from app.models import ApiKey
from app.schemas import MAX_INT, KeyInfo, LinkCreate, LinkOut, LinkPage, LinkStats, LinkUpdate, Text
from app.security import require_api_key
from app.timeutil import as_utc

router = APIRouter(prefix="/api", tags=["links"])


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


@router.get("/me", response_model=KeyInfo, summary="Who am I")
def me(key: ApiKey = Depends(require_api_key)) -> KeyInfo:
    return KeyInfo(name=key.name, prefix=key.prefix, created_at=as_utc(key.created_at))


@router.post("/links", response_model=LinkOut, status_code=status.HTTP_201_CREATED, summary="Shorten a URL")
def create_link(
    data: LinkCreate,
    key: ApiKey = Depends(require_api_key),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LinkOut:
    link = services.create_link(db, key, data, settings)
    return services.to_out(link, settings)


@router.get("/links", response_model=LinkPage, summary="List your links")
def list_links(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0, le=MAX_INT),
    q: Text | None = Query(None, max_length=200, description="Search code, URL or title"),
    key: ApiKey = Depends(require_api_key),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LinkPage:
    rows, total = services.list_links(db, key, limit, offset, q)
    return LinkPage(
        items=[services.to_out(r, settings) for r in rows], total=total, limit=limit, offset=offset
    )


@router.get("/links/{code}", response_model=LinkOut, summary="Get one link")
def get_link(
    code: str,
    key: ApiKey = Depends(require_api_key),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LinkOut:
    return services.to_out(services.get_owned_link(db, key, code), settings)


@router.patch("/links/{code}", response_model=LinkOut, summary="Update a link")
def update_link(
    code: str,
    data: LinkUpdate,
    key: ApiKey = Depends(require_api_key),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LinkOut:
    link = services.get_owned_link(db, key, code)
    return services.to_out(services.update_link(db, link, data, settings), settings)


@router.delete("/links/{code}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a link")
def delete_link(code: str, key: ApiKey = Depends(require_api_key), db: Session = Depends(get_db)) -> Response:
    services.delete_link(db, services.get_owned_link(db, key, code))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/links/{code}/stats", response_model=LinkStats, summary="Click analytics")
def link_stats(
    code: str,
    days: int = Query(30, ge=1, le=365),
    key: ApiKey = Depends(require_api_key),
    db: Session = Depends(get_db),
) -> LinkStats:
    return services.link_stats(db, services.get_owned_link(db, key, code), days)


@router.get(
    "/links/{code}/clicks.csv",
    summary="Export raw clicks as CSV",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/csv": {}}}},
)
def export_clicks(
    code: str, key: ApiKey = Depends(require_api_key), db: Session = Depends(get_db)
) -> StreamingResponse:
    link = services.get_owned_link(db, key, code)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["timestamp_utc", "referrer", "country", "device", "browser", "visitor"])
    for click in services.iter_clicks(db, link):
        writer.writerow(
            [
                as_utc(click.created_at).isoformat(),
                click.referrer_host or "",
                click.country or "",
                click.device,
                click.browser,
                click.visitor_hash[:12],
            ]
        )
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{link.code}-clicks.csv"'},
    )
