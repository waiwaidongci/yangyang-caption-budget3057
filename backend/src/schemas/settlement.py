from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.enums import DeterminationSource, EntryKind, EntryState, QCVerdict


class InspectorInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=64)


class InspectorItem(BaseModel):
    id: UUID
    name: str
    active: bool
    samples: int
    errors: int
    misjudgment: Decimal | None
    created_at: datetime


class SegmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    batch: str = Field(min_length=1, max_length=64)
    seq: int = Field(ge=0, le=1_000_000)


class SegmentImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    segments: list[SegmentInput] = Field(min_length=1, max_length=2000)


class SegmentItem(BaseModel):
    id: UUID
    batch: str
    seq: int
    created_at: datetime
    hold: bool = False
    needs_recut: bool | None = None
    source: DeterminationSource | None = None
    version: int | None = None


class SegmentImportResult(BaseModel):
    imported: int
    segments: list[SegmentItem]


class JudgmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: QCVerdict


class JudgmentItem(BaseModel):
    segment_id: UUID
    inspector_id: UUID
    verdict: QCVerdict
    created_at: datetime


class ArbitrationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    segment_id: UUID
    verdict: QCVerdict


class ArbitrationItem(BaseModel):
    segment_id: UUID
    verdict: QCVerdict
    recorded_at: datetime
    updated_at: datetime


class ArbitrationResult(BaseModel):
    arbitration: ArbitrationItem
    stats_changed: list[UUID]
    recompute_jobs: list[UUID]


class DeterminationItem(BaseModel):
    segment_id: UUID
    needs_recut: bool
    source: DeterminationSource
    version: int
    updated_at: datetime


class LedgerEntryItem(BaseModel):
    id: UUID
    segment_id: UUID
    determination_version: int
    kind: EntryKind
    amount: Decimal
    state: EntryState
    batch_id: UUID | None
    created_at: datetime
    posted_at: datetime | None


class BatchPostInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entry_ids: list[UUID] = Field(min_length=1, max_length=2000)


class BatchItem(BaseModel):
    id: UUID
    entry_count: int
    total: Decimal
    created_at: datetime


class BatchResult(BaseModel):
    batch: BatchItem
    posted: list[LedgerEntryItem]
    deferred: list[UUID]


class SegmentDetail(BaseModel):
    segment: SegmentItem
    determination: DeterminationItem | None
    judgments: list[JudgmentItem]
    arbitration: ArbitrationItem | None
    entries: list[LedgerEntryItem]
