from backend.app.api.common import install_errors
from backend.app.api.router import router
from shared.service import create_service

app = create_service("backend")
app.include_router(router)
install_errors(app)
