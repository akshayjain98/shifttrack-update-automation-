from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import current_account, current_user
from app.core.database import get_db
from app.models import ExecutionStatus, ExecutionType
from app.schemas.automation import ExecutionDetail, ExecutionList
from app.services.history_service import HistoryService

router = APIRouter(prefix="/history", tags=["history"], dependencies=[Depends(current_user)])


@router.get("", response_model=ExecutionList)
def list_history(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    update_id: uuid.UUID | None = None,
    execution_type: ExecutionType | None = None,
    status: ExecutionStatus | None = None,
    db: Session = Depends(get_db),
    account_id: uuid.UUID | None = Depends(current_account),
) -> ExecutionList:
    items, total = HistoryService(db, account_id).list(limit=limit, offset=offset, update_id=update_id,
                                           execution_type=execution_type, status=status)
    return ExecutionList(items=items, total=total)


@router.get("/{execution_id}", response_model=ExecutionDetail)
def get_execution(execution_id: uuid.UUID, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> ExecutionDetail:
    return HistoryService(db, account_id).get(execution_id)


@router.get("/{execution_id}/screenshot")
def screenshot(execution_id: uuid.UUID, name: str | None = Query(default=None, max_length=200), db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> FileResponse:
    path = HistoryService(db, account_id).screenshot_file(execution_id, name)
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})
