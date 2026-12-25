# LinkPulse

[![CI](https://github.com/abdulrehmanh1678-hub/linkpulse/actions/workflows/ci.yml/badge.svg)](https://github.com/abdulrehmanh1678-hub/linkpulse/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20|%203.12%20|%203.13-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-SQLAlchemy%202-009688)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

A self-hosted URL shortener with click analytics. Shorten links through a clean REST API or a small
dashboard, then see who clicked, when, from where and on what device, without storing anyone's IP address.

- **Short links** with random, unambiguous codes or your own custom alias (`/spring-sale`)
- **Expiry** by date and/or by number of clicks, plus pause and resume
- **QR codes** for every link, as PNG or SVG
- **Click analytics**: clicks per day, unique visitors, top referrers, countries, devices and browsers, CSV export
- **API key auth** (keys are stored hashed) with per-key data isolation
- **Rate limiting** per API key and per visitor IP, with standard `X-RateLimit-*` and `Retry-After` headers
- **Dashboard** in plain HTML/JS with a strict Content Security Policy, light and dark mode
- **SQLite or PostgreSQL** through SQLAlchemy 2
- **Docker** image and a `docker compose` stack with PostgreSQL
- **108 tests, 99% coverage**, run in CI on Python 3.11 to 3.13 against both SQLite and PostgreSQL

## Quick start

### With Docker Compose (PostgreSQL)

```bash
git clone https://github.com/abdulrehmanh1678-hub/linkpulse.git
cd linkpulse
docker compose up --build -d
docker compose exec app python -m app.cli create-key "dashboard"
```

Copy the printed key (it is shown once), open <http://localhost:8000/dashboard> and paste it in.
Interactive API docs live at <http://localhost:8000/docs>.

### Locally (SQLite)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
python -m app.cli create-key "me"
uvicorn app.main:create_app --factory --reload
```

## Using the API

Send your key in the `X-API-Key` header (or `Authorization: Bearer <key>`).

```bash
export LP_KEY=lp_...   # from create-key

# Shorten a URL with a custom alias that stops working after 1000 clicks
curl -s -X POST http://localhost:8000/api/links \
  -H "X-API-Key: $LP_KEY" -H "Content-Type: application/json" \
  -d '{"url": "https://example.com/campaigns/spring?utm_source=newsletter",
       "alias": "spring-sale", "title": "Spring sale", "max_clicks": 1000,
       "expires_at": "2027-04-30T23:59:00Z"}'
```

```json
{
  "code": "spring-sale",
  "short_url": "http://localhost:8000/spring-sale",
  "target_url": "https://example.com/campaigns/spring?utm_source=newsletter",
  "title": "Spring sale",
  "expires_at": "2027-04-30T23:59:00Z",
  "max_clicks": 1000,
  "is_active": true,
  "click_count": 0,
  "status": "active",
  "qr_png_url": "http://localhost:8000/spring-sale/qr.png",
  "qr_svg_url": "http://localhost:8000/spring-sale/qr.svg",
  "created_at": "2026-12-23T10:00:00Z"
}
```

```bash
curl -s "http://localhost:8000/api/links/spring-sale/stats?days=7" -H "X-API-Key: $LP_KEY"
```

```json
{
  "code": "spring-sale",
  "total_clicks": 42,
  "period_days": 7,
  "clicks_in_period": 42,
  "unique_visitors": 31,
  "days": [{"date": "2026-12-17", "clicks": 0}, "...", {"date": "2026-12-23", "clicks": 18}],
  "referrers": [{"name": "news.ycombinator.com", "clicks": 20}, {"name": "direct", "clicks": 12}],
  "countries": [{"name": "PK", "clicks": 15}, {"name": "unknown", "clicks": 9}],
  "devices": [{"name": "mobile", "clicks": 26}, {"name": "desktop", "clicks": 16}],
  "browsers": [{"name": "Chrome", "clicks": 24}, {"name": "Safari", "clicks": 13}]
}
```

### Endpoints

| Method | Path | What it does |
| --- | --- | --- |
| `POST` | `/api/links` | Create a short link (`url`, optional `alias`, `title`, `expires_at`, `max_clicks`) |
| `GET` | `/api/links?limit=&offset=&q=` | List your links, newest first, with search |
| `GET` | `/api/links/{code}` | Get one link |
| `PATCH` | `/api/links/{code}` | Change the URL, title, expiry, click limit, or pause/resume with `is_active` |
| `DELETE` | `/api/links/{code}` | Delete a link and its clicks |
| `GET` | `/api/links/{code}/stats?days=30` | Analytics for the last 1 to 365 days |
| `GET` | `/api/links/{code}/clicks.csv` | Raw click export |
| `GET` | `/api/me` | Which key you are using |
| `GET` | `/{code}` | Public redirect (`302`), `404` if unknown, `410` if expired, paused or over its click limit |
| `GET` | `/{code}/qr.png`, `/{code}/qr.svg` | QR code, `?scale=1..20` |
| `GET` | `/health` | Health check (also checks the database) |

### Managing keys

```bash
python -m app.cli create-key "marketing site"   # prints the key once
python -m app.cli list-keys                     # prefix, state, date, name
python -m app.cli revoke-key lp_AbCdEf          # by prefix
```

Each key only sees the links it created. Installing the package (`pip install .`) also gives you a
`linkpulse` command with the same subcommands.

## Configuration

All settings come from environment variables or a `.env` file (see [`.env.example`](.env.example)).

| Variable | Default | Notes |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./linkpulse.db` | e.g. `postgresql+psycopg://user:pass@host:5432/db` |
| `BASE_URL` | `http://localhost:8000` | Used to build short links and QR codes |
| `IP_HASH_SALT` | dev value | Salt for hashing visitor IPs. Unless `BASE_URL` is on localhost, the app only starts with your own |
| `RATE_LIMIT_API_PER_MINUTE` | `60` | Per API key |
| `RATE_LIMIT_REDIRECT_PER_MINUTE` | `300` | Per visitor IP, for redirects and QR codes |
| `CODE_LENGTH` | `7` | 4 to 16 characters |
| `TRUST_PROXY_HEADERS` | `false` | Read the visitor's IP from `X-Forwarded-For` / `X-Real-IP`. Only for use behind a reverse proxy |
| `PROXY_COUNT` | `1` | How many proxies stand in front of the app, e.g. `2` for a CDN and nginx |
| `BOOTSTRAP_API_KEY` | unset | Creates this key on startup if missing (must start with `lp_`, 24+ chars) |

## How it works

```mermaid
flowchart LR
    V[Visitor] -->|GET /code| R[Redirect route]
    R -->|rate limit by IP| L{Link active?}
    L -- no --> E[404 / 410 page]
    L -- yes --> C[Record click<br/>hashed IP, referrer host,<br/>country, device, browser]
    C --> T[302 to target]
    A[API client / dashboard] -->|X-API-Key| API[/api routes/]
    API -->|rate limit by key| S[(SQLite / PostgreSQL)]
    C --> S
```

Some decisions worth calling out:

- **Privacy first.** The raw IP is never stored. Each click keeps a salted SHA-256 of the IP (to count unique
  visitors; whoever has both the database and the salt can still undo it, so keep them apart), the referrer's host name only, and a coarse device and browser label.
- **Only people count.** WhatsApp, Slack, Facebook and the rest open every link that somebody pastes, to draw a
  preview. Those visits, search engines and `HEAD` requests are answered and not counted. For a link with a click
  limit they get a plain page without the target, or a one-time link would be used up before anyone saw it.
- **Accurate counts.** Redirects are `302` with `Cache-Control: no-store`, so browsers come back every time
  instead of caching a `301`. One atomic `UPDATE` both checks the click
  limit and takes the click, so a link for one visitor opens for one, even when twenty click at the same moment.
- **Hashed API keys.** Keys are 256-bit random tokens; only their SHA-256 is stored and the raw key is shown once.
- **Readable codes.** Generated codes skip look-alike characters (`0 O 1 l I`) and retry on the rare collision.
  Custom aliases are validated, case-insensitively unique, and can't shadow routes like `/api` or `/dashboard`.
  One in small letters also opens when somebody types it in capitals.
- **Country is pluggable.** It's read from CDN headers (`CF-IPCountry`, `CloudFront-Viewer-Country`, ...).
  Without a CDN it shows as `unknown`; `app/analytics.py` is the one place to add a GeoIP lookup.
- **Rate limiting** is an in-memory sliding window, which is right for one process. For several workers or
  replicas, back `SlidingWindowLimiter` with Redis (it has a single `hit()` method).
- **Locked-down dashboard.** No framework, no inline scripts or styles, no `innerHTML` with user data, and a
  `default-src 'self'` CSP. The key lives in `sessionStorage` for the current tab only.

## Project layout

```
app/
  main.py          app factory, middleware, router wiring
  config.py        settings (pydantic-settings)
  models.py        ApiKey, Link, Click (SQLAlchemy 2 typed models)
  services.py      link logic and analytics queries
  analytics.py     referrer, user agent, country and visitor hashing
  ratelimit.py     sliding-window limiter
  security.py      API key generation, hashing and auth dependency
  shortcodes.py    code generation and alias rules
  cli.py           key management commands
  routers/         api.py (JSON API), public.py (redirects, QR, dashboard)
  static/          dashboard.html / .css / .js
tests/             108 pytest tests
```

## Development

```bash
pytest --cov=app                     # SQLite
TEST_DATABASE_URL=postgresql+psycopg://lp:lp@localhost:5432/lp_test pytest   # PostgreSQL
ruff check . && ruff format --check .
```

CI runs lint, the test matrix (3 Python versions x 2 databases) and a Docker Compose smoke test that creates a
link, follows it, fetches its QR code and checks the stats.

## Roadmap ideas

- Redis-backed rate limiting and click queue for high traffic
- GeoIP (MaxMind GeoLite2) for country and city without a CDN
- Alembic migrations
- Custom domains per API key
- Webhooks when a link reaches a click goal

## License

[MIT](LICENSE)
