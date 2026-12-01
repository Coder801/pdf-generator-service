# Roadmap

Goal: a live demo anyone can try, and a repository that shows production-grade practices.

Legend: `[x]` done · `[ ]` to do

---

## Stage 0 — Repository setup

- [x] Pin dependency versions (`requirements.txt`), separate dev tools (`requirements-dev.txt`)
- [x] Add `pyproject.toml` with ruff and pytest configuration
- [x] Add `LICENSE` (MIT)
- [x] Lint and format the code with ruff

**Done when:** `ruff check .` passes and dependencies install with one command.

## Stage 1 — Demo web interface

- [x] Serve a UI page at `GET /` from FastAPI; move the health check to `GET /health`
      (update the Railway health check path)
- [x] Two tabs: **From URL** (URL, viewport width, `full`/`a4`, orientation) and
      **From HTML** (editor, file name, orientation)
- [x] "Generate" button with a loading state, in-page PDF preview and a download button
- [x] Ready-made examples: invoice, report with page numbers, landscape table
- [x] Clear error messages (timeout, invalid URL, HTML too large)
- [x] Mobile-friendly layout and dark theme

**Done when:** anyone can open the page and get a PDF from an example in one click.

## Stage 2 — Security and resilience

- [x] **SSRF protection** through an egress proxy that every browser connection goes through
  - [x] Resolve the host and reject loopback, private (`10/8`, `172.16/12`, `192.168/16`),
        link-local (`169.254/16`, cloud metadata), CGNAT and reserved ranges, IPv4 and IPv6
        (including IPv4-mapped, 6to4, NAT64, Teredo)
  - [x] Cover redirects, subresources, `fetch`, WebSockets and DNS rebinding (the proxy
        connects to the address it has checked); `page.route` was not enough — it does not
        see redirects
  - [x] HTML mode: internal addresses blocked, public resources still load (keeps existing
        documents that reference images or fonts by URL working)
  - [x] Remove `--disable-web-security`; keep WebRTC from sending UDP past the proxy
- [x] **Rate limiting** per client IP (10 requests/minute by default) with `429` and
      `Retry-After` (client IP detection fixed in stage 4, see below)
- [x] **Concurrency limit**: at most N browsers at once (`asyncio.Semaphore`), wait in a queue,
      `503` when the wait times out
- [x] **No internal details in errors**: log the exception, return `{detail, code}`
- [x] **Input limits**: `size.width` 320–5120, `size.height` 200–5120, language up to 16
      characters, overall render timeout

**Done when:** requests to `http://localhost`, `http://169.254.169.254` or a page redirecting
to an internal address are rejected, and 50 parallel requests do not crash the container.

## Stage 3 — Tests and CI

- [x] Unit tests: `add_lang_param`, `_content_disposition`, model validation, address policy,
      proxy request parsing, rate limiter, client IP detection, browser slots
- [x] API tests with `TestClient`: `200`, `422`, `429`, `503`, `504`, `500`, response headers
- [x] Integration tests with real Chromium: response starts with `%PDF`, A4 page size,
      orientation, CSS `@page` size, URL modes, examples, SSRF attack scenarios
- [x] Checked that the tests catch regressions: disabling the address policy, the proxy or
      the proxy verdict check makes them fail
- [x] GitHub Actions: ruff, tests and Docker image build with a smoke test on every push and PR
- [x] CI badge in the README; coverage is shown in the job summary and enforced (≥ 80%)
- [ ] Coverage badge — needs an external service (e.g. Codecov) connected to the repository

**Done when:** CI is green and coverage is above 80%.

## Stage 4 — Deployment and observability

- [x] Deploy to Railway: auto-deploy from `main`, health check on `/health`; live at
      <https://pdf-generator-service-production-1736.up.railway.app>
- [x] Verify the protections on the live service: cloud metadata, `localhost` and Railway's
      private network (`*.railway.internal`) are blocked; public pages render
- [x] **Fix found in production:** Railway sends the client IP in `X-Real-IP` and no
      `X-Forwarded-For`, so the stage 2 setting let clients forge their address and bypass the
      rate limit (11 forged requests passed a limit of 10). Now `CLIENT_IP_HEADER=X-Real-IP`;
      re-checked live: forged headers no longer help
- [x] Structured JSON logs that Railway parses into attributes: request log (method, path,
      status, duration), render record (mode, outcome, queue and render time, PDF size),
      request IDs in logs and in `X-Request-ID`; no documents, full URLs or client IPs
- [x] Memory: 3 parallel renders of the report example peak at about 420 MB (measured in
      Docker), so the default limit of 3 browsers fits a 1 GB instance
- [x] Check the demo on a phone (emulated iPhone in WebKit: layout, examples, errors)
- [ ] Custom domain or subdomain (optional; needs a domain and DNS access)

**Done when:** the public link works reliably.

## Stage 5 — Portfolio presentation

- [ ] Demo link, screenshot and GIF at the top of the README
- [ ] "Design notes" section: why two modes, how the A4 scale is computed, how SSRF
      protection works, why the number of browsers is limited
- [ ] Architecture diagram: client → FastAPI → limits → Chromium → PDF
- [ ] GitHub description and topics (`fastapi`, `playwright`, `pdf`, `python`)

**Done when:** within 30 seconds of opening the README it is clear what the project is,
how to try it and what is technically interesting about it.

## Stage 6 — Extras (optional)

- [ ] Browser pool: one running Chromium, a new context per request; before/after
      benchmark (time and memory) in the README
- [ ] Prometheus metrics at `/metrics`
- [ ] Templates: `POST /templates/invoice` renders a PDF from JSON data with Jinja2
- [ ] Smaller Docker image with a multi-stage build
