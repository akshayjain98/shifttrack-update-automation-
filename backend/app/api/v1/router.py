from fastapi import APIRouter

from app.api.v1.endpoints import accounts, auth, automation, calendar, health, history, settings, shifttrack, updates

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(updates.router)
api_router.include_router(automation.router)
api_router.include_router(shifttrack.router)
api_router.include_router(history.router)
api_router.include_router(settings.router)
api_router.include_router(calendar.router)
api_router.include_router(accounts.router)
