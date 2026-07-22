# Bid.Cars VIN Lookup API — self-hosted auction archive

A self-hosted replacement for paid VIN-history subscriptions. Looks up Copart
and IAAI auction records (via the bid.cars public directory) by VIN, and
**permanently archives every record it finds in a local SQLite database** — so
a VIN that was listed today still returns full, valid data weeks or years
later, even if the lot is removed upstream.

Built for a real workload: ~100k VIN checks/month, ~4% hit rate, full auction
details + photos for every hit.

## Why this replaces a subscription

```
                        ┌────────────────────────────────────────────┐
 your app ── VIN ──────▶│  this API                                  │
                        │  1. SQLite archive hit?  → return (no web) │
                        │  2. "not found" cached?  → return (no web) │
                        │  3. otherwise: scrape bid.cars (1 req/sec, │
                        │     retries, backoff), store forever,      │
                        │     return                                 │
                        └────────────────────────────────────────────┘
```

- **Records are permanent.** Once a VIN is captured it is served from disk
  forever. Sold lots are historical fact and are never re-scraped.
- **Misses are cached too.** ~96% of checks are "never listed" — those answers
  are trusted for 7 days (configurable), so repeat checks cost nothing and
  newly listed cars still show up within a week. `refresh=1` forces a live check.
- **Pending auctions converge.** A record captured before its auction ended is
  re-scraped on access after 3 days, so final sale prices fill in automatically.
- **Polite by design.** One global rate limiter (default 1 req/sec + jitter)
  across all threads, exponential-backoff retries, browser-TLS impersonation.
  ~3–4k upstream fetches/day worst case — far under the limiter's ceiling.

**Running cost: a single $5–8/month VPS** (1 vCPU / 1 GB is plenty — SQLite,
no external services). With photo archiving on, add ~2 GB disk/month at 4k
vehicles/month, or keep it off and store CDN URLs only.

## Quick start (Docker — recommended)

```bash
git clone https://github.com/AhsanRiaz786/bid.cars-api
cd bid.cars-api
cp .env.example .env
# set API_KEY in .env:  python3 -c "import secrets; print(secrets.token_urlsafe(32))"
docker compose up -d --build
curl http://127.0.0.1:8000/health
```

The archive lives on the `bidcars_data` volume and survives rebuilds and
upgrades. Back it up by copying `/data/bidcars.db` (and `/data/photos` if
archiving is on).

### Without Docker

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
API_KEY=changeme gunicorn -w 1 --threads 16 -b 0.0.0.0:8000 server:app
```

> Keep `-w 1` (single worker, many threads): the global rate limiter that
> protects your server's IP lives in-process. Scraping is I/O-bound, so
> threads give all the concurrency this workload needs.

## Warm-starting the archive

Have a list of VINs you already paid to look up? Import them once so day-one
traffic is served from cache:

```bash
python warm_cache.py vins.txt      # one VIN per line; ~1 VIN/sec for new ones
```

## API

All `/api/*` endpoints require the `X-API-Key` header when `API_KEY` is set
(always set it in production).

### `GET /api/lookup?vin=4JGDA5HB8HA881503`

Cache-first single lookup. Add `&refresh=1` to force a live scrape.

```json
{
  "success": true,
  "vin": "4JGDA5HB8HA881503",
  "source": "cache",
  "lookup_url": "https://bid.cars/en/lot/0-43890783/...",
  "first_seen_at": "2026-07-01T09:12:44Z",
  "updated_at": "2026-07-01T09:12:44Z",
  "archived_photos": [],
  "data": {
    "lot": "0-43890783", "auction": "iaai",
    "title": "2017 Mercedes-Benz GLE 350",
    "year": 2017, "make": "Mercedes-Benz", "model": "GLE 350",
    "status": "sold", "final_bid": 13250.0,
    "actual_cash_value": 16610.0, "estimate_repair_cost": 4200.0,
    "odometer": 32431, "primary_damage": "Front End",
    "location": "Phoenix (AZ)", "seller": "State Farm Insurance",
    "sale_document": "Salvage Title (Arizona)",
    "photo_urls": ["https://pluto.bid.cars/photos/..."]
  }
}
```

`source` tells you where the answer came from: `cache`, `live`, `refreshed`,
`cache_stale` (upstream down, stale copy served), `negative_cache`.

Not found → `404` with `{"error": "vin_not_found", "source": "live|negative_cache"}`.
Upstream unreachable and nothing cached → `503 upstream_error` (safe to retry).

### `POST /api/batch`

```json
{ "vins": ["VIN1", "VIN2"], "refresh": false }
```

Up to `BATCH_MAX` (default 100) VINs; duplicates resolved once; results in
input order; per-VIN errors never fail the whole batch. Cached VINs return
instantly, fresh ones queue through the rate limiter (~2s each).

### `GET /api/records/<vin>`

Reads **only** the local archive — never scrapes. Use this for "did I already
capture it" checks at zero upstream cost.

### `GET /api/photos/<vin>`

Photo CDN URLs plus locally archived files (served at
`/api/photos/<vin>/<file>` when `ARCHIVE_PHOTOS=true`).

### `GET /api/stats`

Archive size, per-day counters (lookups, cache hits, scrapes, errors) and
`upstream_requests_saved_last_30_days` — the number that proves the cache is
doing its job.

### `GET /health`

Unauthenticated liveness check for uptime monitors.

## Configuration

Everything is an environment variable (see `.env.example`):

| Variable | Default | Meaning |
|---|---|---|
| `API_KEY` | *(empty)* | Require `X-API-Key` on `/api/*`. **Set in production.** |
| `DB_PATH` | `data/bidcars.db` | SQLite archive location |
| `NEGATIVE_TTL_HOURS` | `168` | How long "not found" answers are trusted |
| `REFRESH_PENDING_HOURS` | `72` | Re-check records whose auction hadn't concluded |
| `REFRESH_NOT_SOLD_HOURS` | `336` | Re-check "not sold" lots (they get relisted) |
| `MIN_REQUEST_INTERVAL` | `1.0` | Global seconds between upstream requests |
| `BATCH_MAX` / `BATCH_WORKERS` | `100` / `4` | Batch size / concurrency |
| `ARCHIVE_PHOTOS` | `false` | Download photos to disk (`PHOTOS_DIR`) |

## Capacity math (the client workload)

| | Volume | Upstream requests |
|---|---|---|
| Monthly VIN checks | 100,000 | — |
| First-time misses (~96%) | ~96,000 → negative-cached | ≤ 1 search req each |
| First-time hits (~4%) | ~4,000 → archived forever | 2 reqs each (search + lot page) |
| Repeat checks | whatever they are | **0** |

Worst case ≈ 104k upstream requests/month ≈ **2.4/minute average** — the
default limiter (1/sec) leaves >20× headroom, and every repeat month gets
cheaper as the archive and negative cache fill up.

## Operational notes (honest ones)

- This scrapes bid.cars' public pages. The parser (`parser.py`) is isolated so
  markup changes are a one-file fix; watch `scrape_errors` in `/api/stats` —
  a sudden spike means the site changed or your IP is throttled.
- If bid.cars is briefly down, cached VINs keep answering (`cache_stale`);
  only never-seen VINs return `503`.
- SQLite is deliberate: this is a read-heavy, single-node workload. At 4k new
  records/month the DB grows ~10–15 MB/month. No database server to run.

## Development

```bash
pip install -r requirements-dev.txt
pytest -v          # 25 tests, no network needed (fixtures + fake scraper)
```

```
bid.cars-api/
├── server.py       # Flask API (thin HTTP layer)
├── service.py      # cache-first resolution policy
├── scraper.py      # polite bid.cars client (rate limit, retries)
├── parser.py       # HTML → structured record
├── db.py           # SQLite archive + negative cache + stats
├── photos.py       # optional background photo archiver
├── config.py       # env-driven settings
├── warm_cache.py   # bulk VIN importer
└── tests/          # offline test suite
```
