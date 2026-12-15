from fastapi import APIRouter

from shared.service import create_service

app = create_service("orchestrator")
router = APIRouter(prefix="/api/v1")
app.include_router(router)
