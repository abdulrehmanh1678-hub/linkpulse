"""Turn a raw request into the anonymous facts we store for a click."""

import hashlib
import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import Request

_COUNTRY_HEADERS = ("cf-ipcountry", "cloudfront-viewer-country", "x-vercel-ip-country", "x-country-code")
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_UNKNOWN_COUNTRIES = {"XX", "T1"}  # Cloudflare's "unknown" and "Tor" markers

# Programs that open a link by themselves: chat apps and social sites drawing a preview, and search engines.
# "Cubot" is a make of phone.
_PREVIEW_RE = re.compile(
    r"(?<!cu)bot\b|crawl|spider|slurp|facebookexternalhit|facebookcatalog|whatsapp/|skypeuripreview|preview|"
    r"embedly|iframely|vkshare|mastodon|pleroma|misskey|snapchat ads|google-pagerenderer",
    re.IGNORECASE,
)
_BOT_RE = re.compile(
    r"(?<!cu)bot|crawl|spider|slurp|curl|wget|python-requests|httpx|aiohttp|go-http-client|"
    r"facebookexternalhit|preview|headless",
    re.IGNORECASE,
)
_TABLET_RE = re.compile(r"ipad|tablet|kindle|silk|playbook|(android(?!.*mobile))", re.IGNORECASE)
_MOBILE_RE = re.compile(r"mobi|iphone|ipod|android|blackberry|opera mini|iemobile", re.IGNORECASE)

# Names in any script, IPv4 and IPv6. None of them starts with a sign that a spreadsheet would act on.
_HOST_RE = re.compile(r"[\w:][\w.:-]*")

# Order matters: Edge and Opera include "Chrome", Chrome includes "Safari".
_BROWSERS = (
    ("Edge", re.compile(r"edg(e|a|ios)?/", re.IGNORECASE)),
    ("Opera", re.compile(r"opr/|opera", re.IGNORECASE)),
    ("Samsung Internet", re.compile(r"samsungbrowser", re.IGNORECASE)),
    ("Firefox", re.compile(r"firefox/|fxios/", re.IGNORECASE)),
    ("Chrome", re.compile(r"chrome/|crios/|chromium/", re.IGNORECASE)),
    ("Safari", re.compile(r"safari/", re.IGNORECASE)),
)


@dataclass(frozen=True)
class ClickInfo:
    referrer_host: str | None
    country: str | None
    device: str
    browser: str
    visitor_hash: str


def referrer_host(referer: str | None) -> str | None:
    if not referer:
        return None
    try:
        host = urlsplit(referer.strip()).hostname
    except ValueError:
        return None
    if not host:
        return None
    host = host.lower().removeprefix("www.")
    # The header can hold anything: text too long for the column, or a formula for whoever opens the CSV.
    return host if len(host) <= 253 and _HOST_RE.fullmatch(host) else None


def opens_by_itself(ua: str | None) -> bool:
    """Whether this is a link preview or a crawler, so nobody has clicked anything."""
    return bool(ua and _PREVIEW_RE.search(ua))


def parse_user_agent(ua: str | None) -> tuple[str, str]:
    """Return ``(device, browser)``. Deliberately small: no database, no dependency."""
    if not ua:
        return "other", "other"
    if _BOT_RE.search(ua):
        return "bot", "bot"
    if _TABLET_RE.search(ua):
        device = "tablet"
    elif _MOBILE_RE.search(ua):
        device = "mobile"
    else:
        device = "desktop"
    browser = next((name for name, rx in _BROWSERS if rx.search(ua)), "other")
    return device, browser


def country_from_headers(headers) -> str | None:
    """Country code from a CDN/proxy header. A GeoIP lookup can be plugged in here later."""
    for name in _COUNTRY_HEADERS:
        value = (headers.get(name) or "").strip().upper()
        if _COUNTRY_RE.fullmatch(value) and value not in _UNKNOWN_COUNTRIES:
            return value
    return None


def client_ip(request: Request, proxies: int) -> str:
    """The visitor's address. ``proxies`` is how many reverse proxies of ours the request came through."""
    peer = request.client.host if request.client else "unknown"
    if not proxies:
        return peer
    # Each proxy adds the address that called it at the end. What stands before those, the visitor wrote.
    chain = [part.strip() for line in request.headers.getlist("x-forwarded-for") for part in line.split(",")]
    if chain:
        return _address(chain[-proxies]) or peer if len(chain) >= proxies else peer
    return _address(request.headers.get("x-real-ip", "")) or peer


def _address(text: str) -> str | None:
    """A bare IP address. Some proxies add the port."""
    host = text.strip()
    if host.startswith("["):
        host = host[1:].partition("]")[0]
    elif host.count(":") == 1:
        host = host.partition(":")[0]
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return None


def visitor_hash(ip: str, salt: str) -> str:
    """Salted hash of the visitor IP, so unique visitors can be counted without storing IPs."""
    return hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()


def click_info(request: Request, salt: str, proxies: int) -> ClickInfo:
    device, browser = parse_user_agent(request.headers.get("user-agent"))
    return ClickInfo(
        referrer_host=referrer_host(request.headers.get("referer")),
        country=country_from_headers(request.headers),
        device=device,
        browser=browser,
        visitor_hash=visitor_hash(client_ip(request, proxies), salt),
    )
