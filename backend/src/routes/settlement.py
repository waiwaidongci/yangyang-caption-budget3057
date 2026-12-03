from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.cache import write_allowed
from src.enums import EntryState, Role
from src.errors import Problem
from src.principal import current_user, require
from src.schemas import settlement as schema
from src.services import settlement


router = APIRouter(prefix="/settlement", tags=["Settlement"])


@router.post("/inspectors", response_model=schema.InspectorItem, status_code=201)
def register_inspector(data: schema.InspectorInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"inspector:{user['id']}", 20):
        raise Problem(429, "inspector_limited", "Inspector registration quota reached.")
    return settlement.register_inspector(data, user["id"])


@router.get("/inspectors", response_model=list[schema.InspectorItem])
def list_inspectors(_user=Depends(current_user)):
    return settlement.list_inspectors()


@router.post("/segments", response_model=schema.SegmentImportResult, status_code=201)
def import_segments(data: schema.SegmentImport, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"segments:{user['id']}", 20):
        raise Problem(429, "segments_limited", "Segment import quota reached.")
    return settlement.import_segments(data, user["id"])


@router.get("/segments", response_model=list[schema.SegmentItem])
def list_segments(
    batch: str | None = None,
    hold: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return settlement.list_segments(batch, hold, limit, offset)


@router.get("/segments/{segment_id}", response_model=schema.SegmentDetail)
def segment_detail(segment_id: UUID, _user=Depends(current_user)):
    return settlement.segment_detail(segment_id)


@router.put("/segments/{segment_id}/judgments/{inspector_id}", response_model=schema.JudgmentItem)
def record_judgment(
    segment_id: UUID,
    inspector_id: UUID,
    data: schema.JudgmentInput,
    user=Depends(require(Role.INSPECTOR)),
):
    if not write_allowed(f"judgment:{user['id']}", 120):
        raise Problem(429, "judgment_limited", "Judgment quota reached.")
    return settlement.record_judgment(segment_id, inspector_id, data, user["id"])


@router.post("/arbitrations", response_model=schema.ArbitrationResult, status_code=201)
def record_arbitration(data: schema.ArbitrationInput, user=Depends(require(Role.REVIEWER))):
    if not write_allowed(f"arbitration:{user['id']}", 60):
        raise Problem(429, "arbitration_limited", "Arbitration quota reached.")
    return settlement.record_arbitration(data, user["id"])


@router.get("/entries", response_model=list[schema.LedgerEntryItem])
def list_entries(
    state: EntryState | None = None,
    segment_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return settlement.list_entries(state, segment_id, limit, offset)


@router.post("/batches", response_model=schema.BatchResult, status_code=201)
def post_batch(
    data: schema.BatchPostInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.SETTLER)),
):
    if not write_allowed(f"batch:{user['id']}", 30):
        raise Problem(429, "batch_limited", "Settlement batch quota reached.")
    return settlement.post_batch(data, user["id"], key)


@router.get("/batches", response_model=list[schema.BatchItem])
def list_batches(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return settlement.list_batches(limit, offset)


@router.get("/batches/{batch_id}", response_model=schema.BatchResult)
def batch_detail(batch_id: UUID, _user=Depends(current_user)):
    return settlement.batch_detail(batch_id)
