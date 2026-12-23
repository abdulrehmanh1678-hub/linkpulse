"""Request and response models."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from app.shortcodes import validate_alias

LinkStatus = Literal["active", "expired", "disabled", "limit_reached"]


class LinkCreate(BaseModel):
    # HttpUrl only accepts http and https, so javascript:, data: and ftp: URLs are rejected.
    url: HttpUrl = Field(description="The destination URL (http or https).")
    alias: str | None = Field(None, description="Optional custom short code.")
    title: str | None = Field(None, max_length=200)
    expires_at: datetime | None = Field(None, description="When the link stops working (UTC if no offset).")
    max_clicks: int | None = Field(None, ge=1, description="Stop redirecting after this many clicks.")

    @field_validator("alias")
    @classmethod
    def _alias(cls, value: str | None) -> str | None:
        return None if value is None else validate_alias(value)


class LinkUpdate(BaseModel):
    url: HttpUrl | None = None
    title: str | None = Field(None, max_length=200)
    expires_at: datetime | None = None
    max_clicks: int | None = Field(None, ge=1)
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
