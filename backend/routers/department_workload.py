from __future__ import annotations



import uuid



from fastapi import APIRouter, Depends, Query, Request

from pydantic import BaseModel, Field

from sqlalchemy.orm import Session



from backend.auth import require_user

from backend.db import get_db

from backend.services import department_reassign_service as drs

from backend.services import department_workload_service as dws



router = APIRouter(prefix="/api/department-workload", tags=["department-workload"])





class ReassignBody(BaseModel):

    department_id: uuid.UUID

    kind: str = Field(..., min_length=1, max_length=32)

    entity_id: uuid.UUID

    role_key: str = Field(..., min_length=1, max_length=64)

    new_user_id: uuid.UUID





@router.get("/meta")

def workload_meta(request: Request, db: Session = Depends(get_db)):

    user = require_user(request)

    return dws.meta(db, user)





@router.get("")

def workload(

    request: Request,

    db: Session = Depends(get_db),

    department_id: uuid.UUID | None = Query(default=None),

):

    user = require_user(request)

    return dws.workload(db, user, department_id)





@router.get("/candidates")

def reassign_candidates(

    request: Request,

    db: Session = Depends(get_db),

    department_id: uuid.UUID = Query(...),

    exclude_user_id: uuid.UUID | None = Query(default=None),

):

    user = require_user(request)

    return {

        "candidates": drs.list_candidates(

            db, user, department_id, exclude_user_id=exclude_user_id

        )

    }





@router.post("/reassign")

def reassign_task(request: Request, body: ReassignBody, db: Session = Depends(get_db)):

    user = require_user(request)

    return drs.reassign(

        db,

        user,

        department_id=body.department_id,

        kind=body.kind,

        entity_id=body.entity_id,

        role_key=body.role_key,

        new_user_id=body.new_user_id,

    )

