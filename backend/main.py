from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.errors import register_error_handlers
from app.schemas.health import HealthResponse
from app.services import worker


@asynccontextmanager
async def lifespan(_: FastAPI):
    worker.start()
    yield
    worker.stop()


app = FastAPI(title="InvoicePilot AI", version="0.2.0", lifespan=lifespan)


@app.middleware("http")
async def block_other_sites(request: Request, call_next):
    """Refuse changes sent from pages on other sites (CSRF), on top of the strict cookie."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin:
        own = {f"{scheme}://{request.headers.get('host')}" for scheme in ("http", "https")}
        if origin not in own and origin not in get_settings().cors_origin_list:
            return JSONResponse({"error": {"message": "Request from another site refused"}}, 403)
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)
register_error_handlers(app)
app.include_router(api_router)


@app.get("/health", response_model=HealthResponse, tags=["health"])
def health():
    return HealthResponse()
