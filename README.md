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

The probe makes four GET requests using the first open NDR. It checks the
paginated feed, lookup by AWB, shipment timeline and pincode response. A
non-serviceable pincode is a valid response. No shipment is changed.
On HTTP 429, wait for the reported retry interval. On a transient 5xx, wait
a few seconds before rerunning the probe.

## Project layout

- `app/` holds the application code.
- `tests/` holds automated tests.
- `docs/` holds the pilot discovery document.

Keep the original pilot pack outside the repository. Use the ignored `data/`
directory for local copies and `.env` for local credentials.
