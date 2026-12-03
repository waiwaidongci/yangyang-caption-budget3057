from enum import StrEnum


class Role(StrEnum):
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    READER = "reader"
    INSPECTOR = "inspector"
    SETTLER = "settler"


class QCVerdict(StrEnum):
    PASS = "pass"
    RECUT = "recut"


class DeterminationSource(StrEnum):
    MERGED = "merged"
    ARBITRATION = "arbitration"


class EntryKind(StrEnum):
    DEDUCTION = "deduction"
    ADJUSTMENT = "adjustment"


class EntryState(StrEnum):
    PENDING = "pending"
    POSTED = "posted"
    WITHDRAWN = "withdrawn"


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Verdict(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
