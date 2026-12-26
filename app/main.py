"""FastAPI entry point for the Dellivery NDR rescue pilot."""

from fastapi import FastAPI

app = FastAPI(title="Dellivery NDR Rescue")


@app.get("/health")
async def health() -> dict[str, str]:
    """Check that the API is running without calling the TMS or Gemini."""
    return {"status": "ok"}
