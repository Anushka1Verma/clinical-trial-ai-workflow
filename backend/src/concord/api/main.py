from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from concord.api.routes import field_spec, files, meta, notifications, tickets, workflows
from concord.config import get_settings
from concord.errors import DomainError

API_PREFIX = "/api/v1"


def create_app() -> FastAPI:
    """Build the FastAPI app: CORS, the error handler, and every router under /api/v1."""
    app = FastAPI(
        title="Concord API",
        version="0.1.0",
        description=(
            "Clinical trial workflows. Phase 1: field spec, protocol and lab feed extraction, "
            "consistency check, review, validated dataset."
        ),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(DomainError)
    async def _domain_error(_request: Request, exc: DomainError) -> JSONResponse:
        content: dict[str, object] = {"detail": exc.message}
        if exc.errors:
            content["errors"] = exc.errors
        return JSONResponse(status_code=exc.status_code, content=content)

    for module in (meta, workflows, files, field_spec, tickets, notifications):
        app.include_router(module.router, prefix=API_PREFIX)
    return app


app = create_app()
