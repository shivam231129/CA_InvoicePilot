from fastapi import APIRouter

from app.api.v1 import auth, clients, documents, exports, health, invoices, reports, tax

api_router = APIRouter(prefix="/api/v1")
for module in (health, auth, clients, documents, invoices, exports, reports, tax):
    api_router.include_router(module.router)
