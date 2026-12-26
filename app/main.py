"""FastAPI entry point for the Dellivery NDR rescue pilot."""

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.config import setting
from app.eval_api import router as eval_router


def create_app() -> FastAPI:
    api = FastAPI(title="Dellivery NDR Rescue")

    @api.get("/health")
    async def health() -> dict[str, str]:
        """Check that the API is running without calling the TMS or Gemini."""
        return {"status": "ok"}

    if setting("ENABLE_EVAL").lower() in {"1", "true"}:
        api.include_router(eval_router)

    @api.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        # Default validation errors can echo API keys and customer messages.
        return JSONResponse(status_code=422, content={"detail": "Invalid request body."})

    return api


app = create_app()
