# PDF Generator Service

[![CI](https://github.com/Coder801/pdf-generator-service/actions/workflows/ci.yml/badge.svg)](https://github.com/Coder801/pdf-generator-service/actions/workflows/ci.yml)
[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

A small HTTP service that turns web pages into PDF files. It renders the page in headless
Chromium via [Playwright](https://playwright.dev/python/) and returns the PDF in the response.

Two ways to produce a document:

- **From a URL** — the service opens a public page and prints it, either as one continuous
  page of the content height or split into A4 sheets.
- **From HTML** — the client sends a complete, self-contained HTML document and the service
  prints it to A4. Use this for pages behind a login: the browser in the service needs no
  session and no access to the client's network.

Built with FastAPI; ships with a demo web interface, a Dockerfile and a Railway config.

## Contents

- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Web interface](#web-interface)
- [API](#api)
- [How rendering works](#how-rendering-works)
- [Security](#security)
- [Observability](#observability)
- [Deployment](#deployment)
- [Project structure](#project-structure)
- [Development](#development)
- [Roadmap](#roadmap)
- [License](#license)

## Quick start

### With Docker

```bash
docker build -t pdf-generator-service .
docker run --rm -p 8000:8000 -e DEV_MODE=true pdf-generator-service
```

### Locally

Requires Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium        # on Linux also: playwright install-deps chromium

DEV_MODE=true uvicorn main:app --reload
```

Open [`http://localhost:8000`](http://localhost:8000) for the demo web interface. Interactive API docs are at
[`/docs`](http://localhost:8000/docs) (Swagger UI) and [`/redoc`](http://localhost:8000/redoc).

## Configuration

The service is configured with environment variables. See [`.env.example`](.env.example).

| Variable          | Default | Description                                                                                       |
| ----------------- | ------- | ------------------------------------------------------------------------------------------------- |
| `DEV_MODE`        | `false` | `true` allows CORS requests from any origin. Use for local development only.                      |
| `ALLOWED_ORIGINS` | *empty* | Comma-separated list of origins allowed to call the API. When empty and `DEV_MODE` is off, browsers' cross-origin requests are blocked. |
| `PORT`            | `8000`  | Port used by the Docker image / Procfile.                                                         |
| `RATE_LIMIT_PER_MINUTE` | `10` | Requests per minute from one client IP to the PDF endpoints. `0` disables the limit.       |
| `CLIENT_IP_HEADER` | *empty* (`X-Real-IP` in the Docker image) | Header in which a trusted reverse proxy passes the client IP, used for rate limiting. Railway sends `X-Real-IP` and no `X-Forwarded-For`. Leave empty when clients connect directly: they could forge it. |
| `TRUSTED_PROXY_HOPS` | `0` | For proxies that append to `X-Forwarded-For`: how many of them to trust. The client IP is taken from that position, counting from the right. |
| `LOG_FORMAT`      | `text` (`json` in the Docker image) | `json` writes one JSON object per line (see [Observability](#observability)); `text` is for terminals. |
| `MAX_CONCURRENT_RENDERS` | `3` | Browsers running at the same time. In Docker, 3 parallel renders of the report example peaked at about 420 MB for the whole container.                |
| `RENDER_QUEUE_TIMEOUT` | `30` | Seconds a request may wait for a free browser before `503`.                                 |
| `RENDER_TIMEOUT`  | `60`    | Upper bound for one render in seconds; longer renders end with `504`.                            |

The application reads variables from the process environment only; it does not load `.env`
by itself. Pass the file explicitly, e.g. `docker run --env-file .env ...`.

Rendering constants (default viewport, timeouts, post-load delay) live in
[`app/config.py`](app/config.py).

## Web interface

`GET /` serves a demo page (plain HTML, CSS and JavaScript from [`app/static/`](app/static/),
no build step):

- **From URL** and **From HTML** tabs that call the two API endpoints below;
- ready-made examples — an invoice, a multi-page report with a running header and page
  numbers, a landscape table with a header repeated on every page
  ([`app/static/examples/`](app/static/examples/));
- in-page PDF preview with download, plain-language error messages;
- mobile layout and dark theme.

## API

### `GET /health` — health check

```json
{ "status": "ok", "service": "PDF Generator", "dev_mode": false }
```

### `POST /generate-pdf` — PDF from a URL

Request body:

| Field             | Type                          | Required | Default      | Description                                                                 |
| ----------------- | ----------------------------- | -------- | ------------ | --------------------------------------------------------------------------- |
| `currentPage`     | URL                           | yes      | —            | Page to render.                                                             |
| `currentLanguage` | string                        | no       | `"en"`       | Added to the URL as the `lang` query parameter (replaces an existing one).  |
| `size.width`      | integer, 320–5120 px          | yes      | —            | Viewport width.                                                             |
| `size.height`     | integer, 200–5120 px          | yes      | —            | Viewport height.                                                            |
| `format`          | `"full"` \| `"a4"`            | no       | `"full"`     | `full`: one page, `size.width` wide and as tall as the content. `a4`: the layout is scaled to the sheet width and split into A4 pages. |
| `orientation`     | `"portrait"` \| `"landscape"` | no       | `"portrait"` | Sheet orientation for the `a4` format.                                      |

Example:

```bash
curl -X POST http://localhost:8000/generate-pdf \
  -H "Content-Type: application/json" \
  -d '{
        "currentPage": "https://example.com/report",
        "currentLanguage": "en",
        "size": { "width": 1440, "height": 800 },
        "format": "a4",
        "orientation": "portrait"
      }' \
  --output generated.pdf
```

Response: `200 application/pdf`, downloaded as `generated.pdf`.

### `POST /generate-pdf-html` — PDF from HTML

Request body:

| Field         | Type                          | Required | Default          | Description                                                     |
| ------------- | ----------------------------- | -------- | ---------------- | --------------------------------------------------------------- |
| `html`        | string, up to 20 MiB          | yes      | —                | Complete HTML document with inline CSS, fonts and images.       |
| `orientation` | `"portrait"` \| `"landscape"` | no       | `"portrait"`     | A4 sheet orientation.                                           |
| `filename`    | string, up to 200 chars       | no       | `"document.pdf"` | Name of the downloaded file. `.pdf` is appended when missing; non-ASCII names are supported. |

The page is printed with print media styles, and its own `@page` rule (size, margins,
margin boxes such as page numbers) takes precedence over the A4 default.

Example:

```bash
curl -X POST http://localhost:8000/generate-pdf-html \
  -H "Content-Type: application/json" \
  -d '{
        "html": "<!doctype html><html><head><style>@page { margin: 20mm }</style></head><body><h1>Hello</h1></body></html>",
        "filename": "hello"
      }' \
  --output hello.pdf
```

### Errors

Errors come as JSON: `detail` is a message that can be shown to people, `code` is stable and
meant for programs. Internal details (stack traces, browser messages) are only logged.

```json
{ "detail": "The page took too long to load.", "code": "timeout" }
```

| Status | `code`             | When                                                                    |
| ------ | ------------------ | ----------------------------------------------------------------------- |
| `400`  | `blocked_address`  | The URL, or a redirect, leads to a non-public address (see [Security](#security)). |
| `400`  | `host_not_found`   | The host name does not resolve.                                         |
| `422`  | —                  | The request body fails validation; `detail` lists the fields (FastAPI format). |
| `429`  | `rate_limited`     | Too many requests from this client; see the `Retry-After` header.       |
| `500`  | `render_failed`    | Unexpected rendering failure.                                           |
| `502`  | `page_load_failed` | The page could not be loaded (connection refused, invalid certificate…). |
| `503`  | `busy`             | All browsers stayed busy for `RENDER_QUEUE_TIMEOUT` seconds.            |
| `504`  | `timeout`          | Loading or printing took too long.                                      |

## How rendering works

Each request launches a fresh headless Chromium instance, which is closed when the request ends.

**From a URL** (`/generate-pdf`):

1. Adds `lang=<currentLanguage>` to the URL and checks that its host resolves to a public
   address (before a browser is started).
2. Sets the viewport to `size.width × size.height`.
3. Navigates and waits for network idle (timeout 30 s), then for `<body>` (10 s),
   then pauses 2 s more for animations and lazy content.
4. Prints:
   - `full` — page width = viewport width, page height = height of `<body>`;
   - `a4` — scale = A4 width (794 px portrait / 1123 px landscape at 96 DPI) ÷ viewport
     width, clamped to `0.1–1.0`.

**From HTML** (`/generate-pdf-html`):

1. Sets the viewport to the A4 sheet size at 96 DPI, so the layout is printed at scale 1.
2. Loads the HTML (timeout 30 s) and waits until embedded fonts are ready.
3. Switches to print media and prints to A4, honoring the document's `@page` rule.

Backgrounds are always printed.

Every render takes a slot (at most `MAX_CONCURRENT_RENDERS` at once; others wait in a queue)
and is limited to `RENDER_TIMEOUT` seconds in total.

## Security

The service opens pages that users point it to, so the browser must not become a way into
the network it runs in (SSRF: server-side request forgery). A naive check of the submitted URL
is not enough: the page can redirect to `http://169.254.169.254/` (cloud metadata), embed
`<img src="http://10.0.0.5/admin">`, call `fetch()` from JavaScript or open a WebSocket.

**Egress proxy.** Each Chromium instance gets one way to the network — a small HTTP proxy
inside the service ([`app/egress.py`](app/egress.py)), started for that render:

1. The proxy receives every connection the browser makes: the page, redirects, images,
   scripts, `fetch`, WebSockets (through `CONNECT`), including requests to `localhost`.
2. It resolves the host name itself and refuses the connection when **any** of the addresses
   is loopback, private, link-local (cloud metadata), carrier-grade NAT, reserved or multicast —
   also when wrapped in IPv6 (IPv4-mapped, 6to4, NAT64, Teredo).
3. It then connects to the address it has just checked, so a DNS record that changes between
   the check and the connection (DNS rebinding) cannot redirect the browser.

WebRTC, which could send UDP past the proxy, is limited to proxied connections.
In HTML mode public resources (images, fonts, styles by URL) still load; internal ones do not.

**Abuse limits.** Requests per client IP are rate-limited, the number of browsers is capped
and each render has a time limit, so one client cannot exhaust the memory or CPU.

**Safe errors.** Clients get a short message and a code; exception details stay in the logs.

## Observability

Every request gets an ID: taken from `X-Request-ID` or Railway's `X-Railway-Request-Id` when
present, otherwise generated. It is returned in the `X-Request-ID` response header and added to
every log line written while handling the request.

With `LOG_FORMAT=json` each log line is one JSON object, which Railway parses into attributes:

```json
{"message": "pdf render ok", "level": "info", "logger": "app.routes", "time": "2026-12-01T01:40:12.481+00:00",
 "requestId": "4f1c9a7e2b3d4c5a", "mode": "url", "host": "example.com", "format": "a4",
 "outcome": "ok", "queueMs": 0.1, "renderMs": 3412.7, "pdfBytes": 189792}
```

| Record | Fields |
| ------ | ------ |
| `GET /path 200` (`app.requests`) | `method`, `path`, `status`, `durationMs`. Health checks and static files are logged only when they fail. |
| `pdf render <outcome>` (`app.routes`) | `mode` (`url` / `html`), `outcome` (`ok` or an [error code](#errors)), `queueMs` (wait for a browser), `renderMs`, `pdfBytes`; `host` and `format` for URLs, `htmlBytes` for HTML. |
| `Blocked browser connection to host:port` (`app.egress`) | A page tried to reach a non-public address. |

Logs never contain the HTML document, full URLs (their query strings may hold tokens) or client
IP addresses. Useful queries in Railway's log explorer:

```text
@outcome:blocked_address           # SSRF attempts
@renderMs:>10000                    # slow renders
@queueMs:>1000                      # requests waited for a free browser: raise the limit or memory
@requestId:4f1c9a7e2b3d4c5a        # everything about one request
```

## Deployment

### Railway

[`railway.json`](railway.json) builds the image from the [`Dockerfile`](Dockerfile) and restarts
the service on failure (up to 10 times). Set `ALLOWED_ORIGINS` in the service variables;
Railway provides `PORT` and checks `/health` before switching traffic to a new deployment.

The Docker image is set up for Railway: the client IP for rate limiting comes from `X-Real-IP`,
which Railway's edge proxy writes (it sends no `X-Forwarded-For`, so trusting that header would
let clients forge their address), and logs are JSON. Inside Railway the service is also
reachable on the private network (`*.railway.internal`, IPv6 `fd12::/16`); the egress proxy
blocks those addresses too.

Live instance: <https://pdf-generator-service-production-1736.up.railway.app>

### Heroku-like platforms

[`Procfile`](Procfile) installs Chromium on start and runs uvicorn on `$PORT`.

### Docker

The image is based on `python:3.11-slim`, installs the system libraries Chromium needs and
listens on `$PORT` (default `8000`).

## Project structure

```
.
├── main.py              # ASGI entry point (uvicorn main:app)
├── app/
│   ├── __init__.py      # Application factory, CORS setup, logging
│   ├── config.py        # Settings from environment + rendering constants
│   ├── egress.py        # SSRF protection: address policy and egress proxy
│   ├── errors.py        # Errors returned to clients (status, code, message)
│   ├── limits.py        # Rate limiting and the concurrent browser limit
│   ├── observability.py # JSON / text logs, request IDs, request logging
│   ├── models.py        # Request / response schemas (Pydantic)
│   ├── pdf_service.py   # Rendering with Playwright / Chromium
│   ├── routes.py        # HTTP endpoints
│   └── static/          # Demo web interface
│       ├── index.html
│       ├── styles.css
│       ├── app.js
│       └── examples/    # Example HTML documents
├── Dockerfile
├── Procfile
├── railway.json
├── requirements.txt     # Runtime dependencies (pinned)
├── requirements-dev.txt # Runtime + development tools
├── pyproject.toml       # Project metadata, ruff and pytest settings
└── .env.example
```

## Development

```bash
pip install -r requirements-dev.txt
playwright install chromium

ruff check .         # lint
ruff format .        # format
pytest               # all tests
pytest -m "not browser"   # fast tests only, no Chromium needed
pytest --cov         # tests with coverage (fails under 80%)
```

### Tests

| File | What it covers |
| ---- | -------------- |
| [`tests/test_egress.py`](tests/test_egress.py) | Address policy (IPv4/IPv6 ranges, wrapped addresses), proxy request parsing, the proxy over raw sockets: blocking, forwarding, `CONNECT` tunnels, error replies |
| [`tests/test_limits.py`](tests/test_limits.py) | Sliding-window rate limiter, client IP behind proxies, browser slots |
| [`tests/test_api.py`](tests/test_api.py) | HTTP API with rendering replaced by fakes: parameters, headers, validation, `429` / `503` / `504` / `500`, no internal details in errors |
| [`tests/test_pdf_service.py`](tests/test_pdf_service.py) | URL helpers, translation of browser errors |
| [`tests/test_observability.py`](tests/test_observability.py) | JSON / text log format, request IDs, request and render log records without documents or full URLs |
| [`tests/test_rendering.py`](tests/test_rendering.py) | Real Chromium (`browser` marker): A4 / landscape / CSS `@page` sizes, URL modes, the examples, and SSRF attacks — direct, redirect, images, iframes, `fetch`, WebSocket, beacons |

Tests do not need the internet: a local HTTP server plays the "public" site and another one
plays an internal service that must never receive a request.

### Continuous integration

[GitHub Actions](.github/workflows/ci.yml) runs on every push to `main` and on pull requests:

- **Lint** — `ruff check` and `ruff format --check`;
- **Tests** — the whole suite with Chromium and coverage (summary in the job page);
- **Docker image** — builds the image, starts it and generates a PDF as a smoke test.

## Roadmap

Planned work is tracked in [ROADMAP.md](ROADMAP.md).

## License

[MIT](LICENSE)
