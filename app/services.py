"""Link business logic, kept apart from HTTP so it is easy to test."""

from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

from fastapi import HTTPException, status
from sqlalchemy import Date, cast, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.analytics import ClickInfo
from app.config import Settings
from app.models import ApiKey, Click, Link
from app.schemas import DayCount, LinkCreate, LinkOut, LinkStats, LinkStatus, LinkUpdate, NamedCount
from app.shortcodes import generate_code, is_code
from app.timeutil import as_utc, utcnow

MAX_CODE_ATTEMPTS = 8
UNPROCESSABLE = 422  # named constant differs between Starlette versions
TOP_N = 10


def link_status(link: Link, now: datetime | None = None) -> LinkStatus:
    now = now or utcnow()
    if not link.is_active:
        return "disabled"
    expires = as_utc(link.expires_at)
    if expires is not None and expires <= now:
        return "expired"
    if link.max_clicks is not None and link.click_count >= link.max_clicks:
        return "limit_reached"
    return "active"


def to_out(link: Link, settings: Settings) -> LinkOut:
    base = settings.public_base
    return LinkOut(
        code=link.code,
        short_url=f"{base}/{link.code}",
        target_url=link.target_url,
        title=link.title,
        created_at=as_utc(link.created_at),
        expires_at=as_utc(link.expires_at),
        max_clicks=link.max_clicks,
        is_active=link.is_active,
        click_count=link.click_count,
        status=link_status(link),
        qr_png_url=f"{base}/{link.code}/qr.png",
        qr_svg_url=f"{base}/{link.code}/qr.svg",
    )


def _address(url: str) -> tuple[str | None, int | None]:
    parts = urlsplit(url)
    return parts.hostname, None if parts.port in (80, 443) else parts.port


def _check_target(url: str, settings: Settings) -> None:
    if _address(url) == _address(settings.public_base):
        raise HTTPException(
            UNPROCESSABLE, "That is on this server, and a link to a short link can go in circles."
        )
    if len(url) > settings.max_url_length:
        raise HTTPException(
            UNPROCESSABLE,
            f"URL is longer than {settings.max_url_length} characters.",
        )


def _check_future(expires_at: datetime | None) -> None:
    if expires_at is not None and as_utc(expires_at) <= utcnow():
        raise HTTPException(UNPROCESSABLE, "expires_at must be in the future.")


def create_link(db: Session, owner: ApiKey, data: LinkCreate, settings: Settings) -> Link:
    url = str(data.url)
    _check_target(url, settings)
    _check_future(data.expires_at)

    fields = {
        "target_url": url,
        "title": data.title,
        "owner_id": owner.id,
        "expires_at": as_utc(data.expires_at),
        "max_clicks": data.max_clicks,
    }

    if data.alias:
        if _alias_taken(db, data.alias):
            raise HTTPException(status.HTTP_409_CONFLICT, f"Alias '{data.alias}' is already taken.")
        return _insert(db, Link(code=data.alias, **fields), alias=data.alias)

    for _ in range(MAX_CODE_ATTEMPTS):
        code = generate_code(settings.code_length)
        if not _code_taken(db, code):
            try:
                return _insert(db, Link(code=code, **fields))
            except HTTPException:  # lost a race for the same code; try another
                continue
    raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Could not allocate a short code. Try again.")


def _alias_taken(db: Session, alias: str) -> bool:
    return db.scalar(select(Link.id).where(func.lower(Link.code) == alias.lower())) is not None


def _code_taken(db: Session, code: str) -> bool:
    return db.scalar(select(Link.id).where(Link.code == code)) is not None


def _insert(db: Session, link: Link, alias: str | None = None) -> Link:
    db.add(link)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        detail = f"Alias '{alias}' is already taken." if alias else "Short code collision."
        raise HTTPException(status.HTTP_409_CONFLICT, detail) from exc
    db.refresh(link)
    return link


def get_owned_link(db: Session, owner: ApiKey, code: str) -> Link:
    link = find_public_link(db, code)
    if link is None or link.owner_id != owner.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Link not found.")
    return link


def list_links(
    db: Session, owner: ApiKey, limit: int, offset: int, query: str | None
) -> tuple[list[Link], int]:
    stmt = select(Link).where(Link.owner_id == owner.id)
    if query:
        # % and _ are wildcards to LIKE, and plain characters to whoever is searching.
        text = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        # Both sides are lowered by the database: SQLite only knows how to for A to Z.
        pattern = func.lower(f"%{text}%")
        columns = (Link.code, Link.target_url, Link.title)
        stmt = stmt.where(or_(*(func.lower(column).like(pattern, escape="\\") for column in columns)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Link.created_at.desc(), Link.id.desc()).limit(limit).offset(offset))
    return list(rows), total


def update_link(db: Session, link: Link, data: LinkUpdate, settings: Settings) -> Link:
    changes = data.model_dump(exclude_unset=True)
    if "url" in changes:
        if changes["url"] is None:
            raise HTTPException(UNPROCESSABLE, "url cannot be null.")
        url = str(data.url)
        _check_target(url, settings)
        link.target_url = url
    if "title" in changes:
        link.title = data.title
    if "expires_at" in changes:
        _check_future(data.expires_at)
        link.expires_at = as_utc(data.expires_at)
    if "max_clicks" in changes:
        link.max_clicks = data.max_clicks
    if "is_active" in changes:
        if data.is_active is None:
            raise HTTPException(UNPROCESSABLE, "is_active cannot be null.")
        link.is_active = data.is_active
    db.commit()
    db.refresh(link)
    return link


def delete_link(db: Session, link: Link) -> None:
    db.delete(link)
    db.commit()


def find_public_link(db: Session, code: str) -> Link | None:
    if not is_code(code):
        return None
    # "Spring-Sale" from a poster finds spring-sale. Generated codes nearly always have capitals, so they
    # stay as hard to guess as they were.
    found = {link.code: link for link in db.scalars(select(Link).where(Link.code.in_({code, code.lower()})))}
    return found.get(code) or found.get(code.lower())


def record_click(db: Session, link: Link, info: ClickInfo) -> bool:
    """Count a click, or return False if the link's last one has gone to somebody else."""
    # One statement both checks the limit and takes the click, so the database settles who was first.
    room = or_(Link.max_clicks.is_(None), Link.click_count < Link.max_clicks)
    counted = db.execute(
        update(Link)
        .where(Link.id == link.id, room)
        .values(click_count=Link.click_count + 1)
        .execution_options(synchronize_session=False)
    )
    if counted.rowcount == 0:
        db.rollback()
        return False
    db.add(
        Click(
            link_id=link.id,
            referrer_host=info.referrer_host,
            country=info.country,
            device=info.device,
            browser=info.browser,
            visitor_hash=info.visitor_hash,
        )
    )
    db.commit()
    return True


def _day_expr(db: Session):
    if db.get_bind().dialect.name == "postgresql":
        return cast(func.timezone("UTC", Click.created_at), Date)
    return func.date(Click.created_at)


def _as_date(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _top(db: Session, column, link_id: int, since: datetime, empty_label: str) -> list[NamedCount]:
    label = func.coalesce(column, empty_label)
    rows = db.execute(
        select(label, func.count())
        .where(Click.link_id == link_id, Click.created_at >= since)
        .group_by(label)
        .order_by(func.count().desc(), label)
        .limit(TOP_N)
    )
    return [NamedCount(name=name, clicks=count) for name, count in rows]


def link_stats(db: Session, link: Link, days: int) -> LinkStats:
    today = utcnow().date()
    start_day = today - timedelta(days=days - 1)
    since = datetime(start_day.year, start_day.month, start_day.day, tzinfo=utcnow().tzinfo)
    in_window = (Click.link_id == link.id, Click.created_at >= since)

    clicks_in_period, unique_visitors = db.execute(
        select(func.count(), func.count(func.distinct(Click.visitor_hash))).where(*in_window)
    ).one()
    first_click, last_click = db.execute(
        select(func.min(Click.created_at), func.max(Click.created_at)).where(Click.link_id == link.id)
    ).one()

    day = _day_expr(db)
    per_day = {
        _as_date(d): n for d, n in db.execute(select(day, func.count()).where(*in_window).group_by(day))
    }
    series = [
        DayCount(date=start_day + timedelta(days=i), clicks=per_day.get(start_day + timedelta(days=i), 0))
        for i in range(days)
    ]

    return LinkStats(
        code=link.code,
        total_clicks=link.click_count,
        period_days=days,
        clicks_in_period=clicks_in_period,
        unique_visitors=unique_visitors,
        first_click=as_utc(first_click),
        last_click=as_utc(last_click),
        days=series,
        referrers=_top(db, Click.referrer_host, link.id, since, "direct"),
        countries=_top(db, Click.country, link.id, since, "unknown"),
        devices=_top(db, Click.device, link.id, since, "other"),
        browsers=_top(db, Click.browser, link.id, since, "other"),
    )


def iter_clicks(db: Session, link: Link):
    return db.scalars(select(Click).where(Click.link_id == link.id).order_by(Click.created_at, Click.id))
