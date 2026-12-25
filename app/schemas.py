"""Request and response models."""

import re
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, HttpUrl, field_validator

from app.shortcodes import validate_alias
from app.timeutil import as_utc

# What an INTEGER column holds in PostgreSQL. SQLite stores more, and then crashes on more still.
MAX_INT = 2**31 - 1


# NUL, which PostgreSQL refuses, and halves of characters like emoji, which JSON allows and UTF-8 doesn't.
_UNSTORABLE = re.compile("[\\0\\ud800-\\udfff]")


def _storable_text(value: str) -> str:
    if _UNSTORABLE.search(value):
        raise ValueError("has a character that can't be stored")
    return value


def _storable_time(value: datetime) -> datetime:
    try:
        return as_utc(value)
    except OverflowError:
        raise ValueError("is too far away") from None


Text = Annotated[str, AfterValidator(_storable_text)]
Moment = Annotated[datetime, AfterValidator(_storable_time)]

LinkStatus = Literal["active", "expired", "disabled", "limit_reached"]


class LinkCreate(BaseModel):
    # HttpUrl only accepts http and https, so javascript:, data: and ftp: URLs are rejected.
    url: HttpUrl = Field(description="The destination URL (http or https).")
    alias: str | None = Field(None, description="Optional custom short code.")
    title: Text | None = Field(None, max_length=200)
    expires_at: Moment | None = Field(None, description="When the link stops working (UTC if no offset).")
    max_clicks: int | None = Field(
        None, ge=1, le=MAX_INT, description="Stop redirecting after this many clicks."
    )

    @field_validator("alias")
    @classmethod
    def _alias(cls, value: str | None) -> str | None:
        return None if value is None else validate_alias(value)


class LinkUpdate(BaseModel):
    url: HttpUrl | None = None
    title: Text | None = Field(None, max_length=200)
    expires_at: Moment | None = None
    max_clicks: int | None = Field(None, ge=1, le=MAX_INT)
    is_active: bool | None = None


class LinkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    short_url: str
    target_url: str
    title: str | None
    created_at: datetime
    expires_at: datetime | None
    max_clicks: int | None
    is_active: bool
    click_count: int
    status: LinkStatus
    qr_png_url: str
    qr_svg_url: str


class LinkPage(BaseModel):
    items: list[LinkOut]
    total: int
    limit: int
    offset: int


class DayCount(BaseModel):
    date: date
    clicks: int


class NamedCount(BaseModel):
    name: str
    clicks: int


class LinkStats(BaseModel):
    code: str
    total_clicks: int
    period_days: int
    clicks_in_period: int
    unique_visitors: int
    first_click: datetime | None
    last_click: datetime | None
    days: list[DayCount]
    referrers: list[NamedCount]
    countries: list[NamedCount]
    devices: list[NamedCount]
    browsers: list[NamedCount]


class KeyInfo(BaseModel):
    name: str
    prefix: str
    created_at: datetime
