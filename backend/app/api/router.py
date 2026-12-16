from fastapi import APIRouter

from backend.app.api import auth, organizations

router = APIRouter(prefix="/api/v1")
router.include_router(auth.router)
router.include_router(organizations.router)
