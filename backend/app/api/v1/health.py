from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.health import DatabaseHealthResponse

router = APIRouter(tags=["health"])


@router.get("/health/db", response_model=DatabaseHealthResponse)
def database_health(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return DatabaseHealthResponse()
