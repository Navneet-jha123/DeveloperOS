"""API router aggregation."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import (
    agent,
    agent_workflows,
    approvals,
    auth,
    backups,
    calendar,
    devices,
    documents,
    code_index,
    events,
    ideas,
    creator,
    ecosystem,
    executions,
    opencode,
    opportunities,
    notifications,
    projects,
    quality,
    releases,
    reminders,
    search,
    system,
    tasks,
)

api_router = APIRouter()
api_router.include_router(system.router)
api_router.include_router(auth.router)
api_router.include_router(agent.router)
api_router.include_router(agent_workflows.router)
api_router.include_router(projects.router)
api_router.include_router(tasks.router)
api_router.include_router(devices.router)
api_router.include_router(documents.router)
api_router.include_router(code_index.router)
api_router.include_router(approvals.router)
api_router.include_router(opencode.router)
api_router.include_router(executions.router)
api_router.include_router(events.router)
api_router.include_router(backups.router)
api_router.include_router(calendar.router)
api_router.include_router(ecosystem.router)
api_router.include_router(ideas.router)
api_router.include_router(quality.router)
api_router.include_router(search.router)
api_router.include_router(releases.router)
api_router.include_router(opportunities.router)
api_router.include_router(notifications.router)
api_router.include_router(reminders.router)
api_router.include_router(creator.router)

__all__ = ["api_router"]
