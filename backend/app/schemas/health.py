from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["healthy"] = "healthy"


class DatabaseHealthResponse(HealthResponse):
    database: Literal["connected"] = "connected"
