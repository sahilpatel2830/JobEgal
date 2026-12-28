from contextlib import asynccontextmanager

from fastapi import FastAPI

from jobegal.config import Settings
from jobegal.logging_config import application_logger

logger = application_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    Settings()
    logger.info("api.started")
    yield
    logger.info("api.stopped")


app = FastAPI(title="JobEgal", lifespan=lifespan, docs_url=None, redoc_url=None)


@app.get("/health")
async def health() -> dict[str, str]:
    """Process liveness, independent of provider and database availability."""
    return {"status": "ok", "service": "jobegal"}
