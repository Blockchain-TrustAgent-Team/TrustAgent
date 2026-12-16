from fastapi import APIRouter

from backend.app.api import auth, catalog, organizations, plans, tasks

router = APIRouter(prefix="/api/v1")
router.include_router(auth.router)
router.include_router(organizations.router)
router.include_router(catalog.router)
router.include_router(tasks.router)
router.include_router(plans.router)
