from fastapi import FastAPI

from app.errors import register_error_handlers
from app.routes import decide, health

# ONE process, ONE uvicorn worker: every night's state lives in this process's memory.
# docs_url/redoc_url off: those pages are HTML, and every response must be JSON.
# redirect_slashes off: /health/ is an unknown route (404), not a 307 redirect.
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
register_error_handlers(app)
app.include_router(health.router)
app.include_router(decide.router)
