# Dellivery NDR rescue

This pilot will help customers resolve failed cash-on-delivery attempts over
chat and record confirmed changes in the transport management system (TMS).
See [discovery and pilot goals](docs/discovery.md) for scope and success metrics.

## Local setup

Use Python 3.12. From the repository root in Windows PowerShell, create the
environment once and verify that Python can import the project.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip --version
.\.venv\Scripts\python.exe -c "import app, tests, sys; print(sys.version); print(app.__file__)"
```

The setup uses the environment's Python directly, so activation is optional.
There are no third-party application dependencies yet.

## Check the TMS sandbox

Use the existing local tenant. On a fresh checkout, obtain a tenant key from
the [sandbox](https://d2fx6o52qv8n2b.cloudfront.net/) and set
`TMS_API_KEY` in your environment or in a local `.env` file as
`TMS_API_KEY=your_key_here`.

```powershell
.\.venv\Scripts\python.exe .\scripts\probe_tms.py
```

The probe uses the TMS client to make four GET requests before retries. It checks the
paginated feed, lookup by AWB, shipment timeline and pincode response. A
non-serviceable pincode is a valid response. No shipment is changed.

## Test the TMS client offline

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Tests use simulated HTTP responses and isolated SQLite files. They exercise
pagination, rate limits, retries, shipment actions and recovery when a
successful booking loses its response. They do not use your tenant key.

## Use the client safely

- `app/tms.py` accepts a key per client. All clients using the same key in one
  Python process share a rolling 30-request limit per minute. Run a single
  worker for the pilot. Each retry counts toward the limit.
- The client makes up to four attempts for connection errors, HTTP 429 and
  5xx responses. It honors `Retry-After` and otherwise waits 1, 2 and 4 seconds.
- Give each confirmed action a stable `intent_id`. Reuse that ID and the
  original arguments when retrying, including after restart. A different
  action needs a new ID. The client commits the request and its idempotency
  key to `data/tms.sqlite3` before posting. Keep this private directory on
  persistent storage because requests can contain customer addresses.
- The client treats HTTP 200, 201 and 204 as successful writes. A timeout
  or other unconfirmed response must leave the customer outcome pending.
  A successful write alone does not establish that delivery succeeded.

## Project layout

- `app/` holds the application code.
- `tests/` holds automated tests.
- `docs/` holds the pilot discovery document.

Keep the original pilot pack outside the repository. Use the ignored `data/`
directory for local copies and `.env` for local credentials.
