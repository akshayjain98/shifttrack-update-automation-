from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import current_account, current_user
from app.core.database import get_db
from app.models import UpdateStatus
from app.schemas.update import (
    GenerateRequest,
    GenerateResponse,
    UpdateCreate,
    UpdateList,
    UpdateOut,
    UpdateUpdate,
)
from app.services.update_service import UpdateService
from app.utils.helpers import local_today

router = APIRouter(prefix="/updates", tags=["updates"], dependencies=[Depends(current_user)])


@router.post("/generate", response_model=GenerateResponse)
def generate(body: GenerateRequest, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> GenerateResponse:
    svc = UpdateService(db, account_id=account_id)
    if body.update_id:
        upd = svc.get(body.update_id)
        upd.yesterday_work, upd.today_plan, upd.blockers = body.yesterday_work, body.today_plan, body.blockers
        gen = svc.generate_for(upd)
        db.commit()
        return GenerateResponse(content=gen.content, method=gen.method, warnings=gen.warnings,
                                ai_used=gen.method.startswith("ai"), update=UpdateOut.model_validate(upd))
    gen = svc.generator().generate(body.yesterday_work, body.today_plan, body.blockers)
    return GenerateResponse(content=gen.content, method=gen.method, warnings=gen.warnings, ai_used=gen.method.startswith("ai"))


@router.post("", response_model=UpdateOut, status_code=status.HTTP_201_CREATED)
def create_update(body: UpdateCreate, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> UpdateOut:
    svc = UpdateService(db, account_id=account_id)
    upd = svc.create(
        update_date=body.update_date or local_today(),
        yesterday_work=body.yesterday_work,
        today_plan=body.today_plan,
        blockers=body.blockers,
        final_content=body.final_content,
        form_values=body.form_values,
    )
    if body.generate:
        svc.generate_for(upd)
        db.commit()
    return UpdateOut.model_validate(upd)


@router.get("", response_model=UpdateList)
def list_updates(
    status_filter: UpdateStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    account_id: uuid.UUID | None = Depends(current_account),
) -> UpdateList:
    items, total = UpdateService(db, account_id=account_id).repo.list(status=status_filter, limit=limit, offset=offset)
    return UpdateList(items=[UpdateOut.model_validate(i) for i in items], total=total)


class RandomRequest(BaseModel):
    update_date: date


@router.post("/random", response_model=UpdateOut)
def random_update(body: RandomRequest, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> UpdateOut:
    """Fill a day's update with a random text from your update list."""
    return UpdateOut.model_validate(UpdateService(db, account_id=account_id).randomize(body.update_date))


@router.get("/today", response_model=UpdateOut | None)
def today_update(db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> UpdateOut | None:
    upd = UpdateService(db, account_id=account_id).repo.get_by_date(local_today())
    return UpdateOut.model_validate(upd) if upd else None


@router.get("/{update_id}", response_model=UpdateOut)
def get_update(update_id: uuid.UUID, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> UpdateOut:
    return UpdateOut.model_validate(UpdateService(db, account_id=account_id).get(update_id))


@router.put("/{update_id}", response_model=UpdateOut)
def put_update(update_id: uuid.UUID, body: UpdateUpdate, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> UpdateOut:
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if not changes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No changes supplied")
    return UpdateOut.model_validate(UpdateService(db, account_id=account_id).update(update_id, changes))


@router.delete("/{update_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_update(update_id: uuid.UUID, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> Response:
    UpdateService(db, account_id=account_id).delete(update_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{update_id}/approve", response_model=UpdateOut)
def approve(update_id: uuid.UUID, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> UpdateOut:
    return UpdateOut.model_validate(UpdateService(db, account_id=account_id).approve(update_id))


@router.post("/{update_id}/revoke-approval", response_model=UpdateOut)
def revoke(update_id: uuid.UUID, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> UpdateOut:
    return UpdateOut.model_validate(UpdateService(db, account_id=account_id).revoke_approval(update_id))
