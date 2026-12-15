from fastapi import APIRouter

from shared.service import create_service

app = create_service("org2-agents")
router = APIRouter(prefix="/api/v1")
app.include_router(router)
