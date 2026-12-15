from uuid import uuid4

from fastapi import FastAPI, Request

from shared.config import load_settings
from shared.schemas.http import Health

load_settings()


def create_service(name: str) -> FastAPI:
    app = FastAPI(title=f"TrustAgent / {name}", version="0.1.0")

    @app.middleware("http")
    async def identify(request: Request, call_next):
        request.state.request_id = request.headers.get("X-Request-ID") or str(uuid4())
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.get("/health")
    def health() -> Health:
        return Health(service=name)

    return app
