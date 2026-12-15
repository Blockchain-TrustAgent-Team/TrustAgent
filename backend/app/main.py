from backend.app.api.router import router
from shared.service import create_service

app = create_service("backend")
app.include_router(router)
