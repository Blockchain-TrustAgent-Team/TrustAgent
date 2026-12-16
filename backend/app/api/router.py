from fastapi import APIRouter

from backend.app.api import auth

router = APIRouter(prefix="/api/v1")
router.include_router(auth.router)
