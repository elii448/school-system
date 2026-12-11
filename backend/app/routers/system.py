"""``/api/v1/system`` — durability status, backup history and a manual run.

Administrator only: ``system:read`` for the two GETs, ``system:write`` for the
run, both from the capability matrix, which grants them to the administrator and
to nobody else. There is deliberately **no restore route** — restoring replaces
the database file and must never happen while the app is serving.

``POST /system/backups/run`` is synchronous in contract terms. The archive work
runs in a worker thread (``asyncio.to_thread``) so the request cannot stall the
event loop, but the response is not returned until the backup has finished and
its run row is complete.

The 500 body is deliberately constant: a raw SQLite message or an absolute path
in ``detail`` would leak filesystem internals to the client, while the full
exception is logged and the (admin-only) run row keeps its error for the
operator.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from app import audit
from app.config import settings, utcnow
from app.dependencies import DbSession, require_capability
from app.errors import InternalError
from app.models.backup_run import BackupRun
from app.models.user import User
from app.pagination import Page, PageParams, page_params, paginate
from app.schemas.system import BackupRunSummary, SystemStatus
from app.services import backup_service

router = APIRouter()
logger = logging.getLogger(__name__)

_PROBLEM = {"content": {"application/problem+json": {}}}
STALE_HOURS = backup_service.STALE_AFTER.total_seconds() / 3600.0

SystemReader = Annotated[User, Depends(require_capability("system:read"))]
SystemWriter = Annotated[User, Depends(require_capability("system:write"))]


def _as_utc(value: Any) -> Any:
    """SQLite returns naive datetimes; the wire contract is UTC-aware."""
    if value is None:
        return None
    return backup_service.as_utc(value)


@router.get(
    "/status",
    response_model=SystemStatus,
    responses={401: _PROBLEM, 403: _PROBLEM},
)
async def system_status(db: DbSession, actor: SystemReader) -> SystemStatus:
    """Version, database location and whether the last backup is stale."""
    last = (
        await db.execute(
            select(BackupRun)
            .where(BackupRun.status == "success")
            .order_by(BackupRun.finished_at.desc(), BackupRun.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    backup_count = int((await db.execute(select(func.count()).select_from(BackupRun))).scalar_one())

    last_backup_at = _as_utc(last.finished_at) if last is not None else None
    age_hours: float | None = None
    if last_backup_at is not None:
        age_hours = round((utcnow() - last_backup_at).total_seconds() / 3600.0, 2)
    is_stale = last_backup_at is None or (age_hours is not None and age_hours > STALE_HOURS)

    return SystemStatus(
        app_version=settings.app_version,
        database_path=str(backup_service.default_database_path()),
        last_backup_at=last_backup_at,
        last_backup_age_hours=age_hours,
        is_stale=is_stale,
        backup_count=backup_count,
        currency=settings.currency,
    )


@router.get(
    "/backups",
    response_model=Page[BackupRunSummary],
    responses={401: _PROBLEM, 403: _PROBLEM, 422: _PROBLEM},
)
async def list_backups(
    db: DbSession,
    actor: SystemReader,
    params: Annotated[PageParams, Depends(page_params)],
) -> Page[BackupRunSummary]:
    """Backup history, newest first, in the shared page envelope."""
    page = await paginate(
        db,
        select(BackupRun).order_by(BackupRun.id.desc()),
        params.page,
        params.page_size,
        id_column=BackupRun.id,
    )
    return Page[BackupRunSummary](
        items=[BackupRunSummary.model_validate(row) for row in page.items],
        total=page.total,
        page=page.page,
        page_size=page.page_size,
    )


@router.post(
    "/backups/run",
    response_model=BackupRunSummary,
    responses={401: _PROBLEM, 403: _PROBLEM, 500: _PROBLEM},
)
async def run_backup(db: DbSession, actor: SystemWriter) -> BackupRunSummary:
    """Take a backup now and return its completed run row."""
    database_path = backup_service.default_database_path()
    run = BackupRun(
        started_at=utcnow(),
        status="running",
        triggered_by="api",
    )
    db.add(run)
    await db.flush()
    run_id = run.id
    await audit.record(
        db,
        actor=actor,
        action="system.backup_run",
        entity_type="backup_run",
        entity_id=run_id,
        after={"triggered_by": "api"},
    )
    await db.commit()

    try:
        await asyncio.to_thread(
            backup_service.create_backup,
            database_path,
            settings.backup_dir,
            triggered_by="api",
            run_id=run_id,
        )
    except Exception as exc:  # noqa: BLE001 - every failure becomes backup_failed
        logger.exception("API-triggered backup failed")
        raise InternalError("The backup could not be completed", code="backup_failed") from exc

    await db.refresh(run)
    return BackupRunSummary.model_validate(run)
