from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db import init_db
from app.errors import register_error_handlers
from app.routes import health


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


# docs_url/redoc_url off: those pages are HTML, and every response must be JSON.
# redirect_slashes off: /health/ is an unknown route (404), not a 307 redirect.
app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, redirect_slashes=False)
register_error_handlers(app)
app.include_router(health.router)
