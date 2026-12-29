from fastapi import APIRouter

from app.api.routes import admin, logbook

api_router = APIRouter()
api_router.include_router(logbook.router)
api_router.include_router(admin.router)
