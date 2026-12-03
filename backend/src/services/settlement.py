"""外包字幕质检扣费结算:初判按可靠度合并、仲裁终裁、误判率重估与明细分批入账。"""
from decimal import Decimal

from src.cache import wake_worker
from src.config import settings
from src.database import pool
from src.domain.settlement import deduction_target, default_rate, merge_needs_recut, misjudgment_rate, reliability
from src.enums import EntryKind, QCVerdict
from src.errors import Problem
from src.models import audit
from src.models import settlement as st


# ---- 内部:判定与翻案 ----

def _set_determination(conn, segment_id, needs_recut, source):
    """写入最新判定。判定翻转时撤回待入账旧单、保留已入账原单,并按累计实扣补差。"""
    current = st.determination_for_update(conn, segment_id)
    if current is None:
        st.determination_insert(conn, segment_id, needs_recut, source)
        if needs_recut:
            st.entry_insert(conn, segment_id, 1, EntryKind.DEDUCTION, settings.deduction_amount)
        return True
    if source == "merged" and current["source"] == "arbitration":
        return False  # 有仲裁的片段以仲裁为准
    if current["needs_recut"] == needs_recut:
        if source == "arbitration" and current["source"] != "arbitration":
            st.determination_update(conn, segment_id, needs_recut, source, current["version"])
        return False
    version = current["version"] + 1
    st.determination_update(conn, segment_id, needs_recut, source, version)
    st.entries_withdraw_pending(conn, segment_id)
    posted = st.entries_posted_total(conn, segment_id)
    diff = deduction_target(needs_recut, settings.deduction_amount) - posted
    if diff != 0:
        st.entry_insert(conn, segment_id, version, EntryKind.ADJUSTMENT, diff)
    audit.record(conn, None, "determination.flipped", segment_id, {
        "needs_recut": needs_recut, "source": source, "version": version,
        "posted_total": str(posted), "adjustment": str(diff),
    })
    return True


def _merged_verdict(conn, segment_id):
    votes = []
    for row in st.judgments_with_rates(conn, segment_id):
        rate = row["misjudgment"]
        rate = float(rate) if rate is not None else default_rate()
        votes.append((row["verdict"] == QCVerdict.RECUT, reliability(rate)))
    return merge_needs_recut(votes)


def _refresh_and_schedule(conn, inspector_id):
    """按已仲裁样本重估误判率。发生变化时暂停相关片段入账并排队重算。返回 (是否变化, 新作业 id)。"""
    counts = st.stats_counts(conn, inspector_id)
    rate = round(misjudgment_rate(counts["errors"], counts["samples"]), 4)
    current = st.stats_for_update(conn, inspector_id)
    if current is not None and current["misjudgment"] == Decimal(str(rate)):
        return False, None
    st.stats_upsert(conn, inspector_id, counts["samples"], counts["errors"], rate)
    st.hold_merged_segments(conn, inspector_id)
    job = st.job_enqueue(conn, inspector_id)
    return True, (job["id"] if job else None)


# ---- 质检员与片段 ----

def register_inspector(data, actor_id):
    with pool.connection() as conn:
        created = st.inspector_insert(conn, data.name)
        if created is None:
            inspector = st.inspector_with_stats(conn, st.inspector_by_name_id(conn, data.name))
        else:
            inspector = st.inspector_with_stats(conn, created["id"])
            audit.record(conn, actor_id, "inspector.registered", created["id"], {"name": data.name})
    return inspector


def list_inspectors():
    with pool.connection() as conn:
        return st.inspectors_list(conn)


def import_segments(data, actor_id):
    seen = set()
    for item in data.segments:
        key = (item.batch, item.seq)
        if key in seen:
            raise Problem(422, "segment_duplicate", "Segment keys must be unique within the import.")
        seen.add(key)
    with pool.connection() as conn:
        created = [row for item in data.segments if (row := st.segment_insert(conn, item.batch, item.seq))]
        if created:
            audit.record(conn, actor_id, "segments.imported", "segments", {"imported": len(created)})
    return {"imported": len(created), "segments": created}


def list_segments(batch, hold, limit, offset):
    with pool.connection() as conn:
        return st.segments_list(conn, batch, hold, limit, offset)


def segment_detail(segment_id):
    with pool.connection() as conn:
        segment = st.segment_by_id(conn, segment_id)
        if segment is None:
            raise Problem(404, "segment_missing", "Segment was not found.")
        determination = st.determination_get(conn, segment_id)
        segment = {
            **segment, "hold": st.segment_held(conn, segment_id),
            "needs_recut": determination["needs_recut"] if determination else None,
            "source": determination["source"] if determination else None,
            "version": determination["version"] if determination else None,
        }
        return {
            "segment": segment,
            "determination": determination,
            "judgments": st.judgments_of_segment(conn, segment_id),
            "arbitration": st.arbitration_get(conn, segment_id),
            "entries": st.entries_of_segment(conn, segment_id),
        }


# ---- 初判与仲裁 ----

def record_judgment(segment_id, inspector_id, data, actor_id):
    with pool.connection() as conn:
        if st.segment_by_id(conn, segment_id, lock=True) is None:
            raise Problem(404, "segment_missing", "Segment was not found.")
        if st.inspector_by_id(conn, inspector_id) is None:
            raise Problem(404, "inspector_missing", "Inspector was not found.")
        existing = st.judgment_get(conn, segment_id, inspector_id)
        if existing is not None:
            if existing["verdict"] == data.verdict:
                return existing
            raise Problem(409, "judgment_finalized", "This inspector already judged the segment.")
        judgment = st.judgment_insert(conn, segment_id, inspector_id, data.verdict)
        changed = False
        if st.arbitration_get(conn, segment_id) is None:
            _set_determination(conn, segment_id, _merged_verdict(conn, segment_id), "merged")
        else:
            changed, _job = _refresh_and_schedule(conn, inspector_id)
        audit.record(conn, actor_id, "judgment.recorded", segment_id, {
            "inspector": str(inspector_id), "verdict": data.verdict.value,
        })
    if changed:
        wake_worker()
    return judgment


def record_arbitration(data, actor_id):
    with pool.connection() as conn:
        if st.segment_by_id(conn, data.segment_id, lock=True) is None:
            raise Problem(404, "segment_missing", "Segment was not found.")
        existing = st.arbitration_get(conn, data.segment_id)
        if existing is not None and existing["verdict"] == data.verdict:
            return {"arbitration": existing, "stats_changed": [], "recompute_jobs": []}
        arbitration = st.arbitration_upsert(conn, data.segment_id, data.verdict)
        _set_determination(conn, data.segment_id, data.verdict == QCVerdict.RECUT, "arbitration")
        st.holds_clear_segment(conn, data.segment_id)
        changed, jobs = [], []
        for judge in st.judgments_of_segment(conn, data.segment_id):
            inspector_id = judge["inspector_id"]
            did_change, job_id = _refresh_and_schedule(conn, inspector_id)
            if did_change and inspector_id not in changed:
                changed.append(inspector_id)
            if job_id is not None:
                jobs.append(job_id)
        audit.record(conn, actor_id, "arbitration.recorded", data.segment_id, {
            "verdict": data.verdict.value, "stats_changed": [str(i) for i in changed],
        })
    if changed:
        wake_worker()
    return {"arbitration": arbitration, "stats_changed": changed, "recompute_jobs": jobs}


# ---- 入账 ----

def list_entries(state, segment_id, limit, offset):
    with pool.connection() as conn:
        return st.entries_list(conn, state.value if state else None, segment_id, limit, offset)


def _batch_result(batch, posted, deferred):
    return {"batch": batch, "posted": posted, "deferred": deferred}


def post_batch(data, actor_id, key):
    if len(set(data.entry_ids)) != len(data.entry_ids):
        raise Problem(400, "entry_ids_duplicate", "Entry IDs must be unique within a batch.")
    requested = sorted(str(entry_id) for entry_id in data.entry_ids)
    with pool.connection() as conn:
        if key is not None:
            existing = st.batch_by_key(conn, actor_id, key)
            if existing is not None:
                if sorted(existing["requested"]) != requested:
                    raise Problem(409, "request_key_conflict", "Use a different idempotency key for this batch.")
                return _batch_result(existing, st.entries_of_batch(conn, existing["id"]), [])
        rows = st.entries_for_posting(conn, list(data.entry_ids))
        found = {row["id"] for row in rows}
        missing = [str(entry_id) for entry_id in data.entry_ids if entry_id not in found]
        if missing:
            raise Problem(404, "entry_missing", f"Ledger entries were not found: {', '.join(missing)}.")
        settled = [str(row["id"]) for row in rows if row["state"] != "pending"]
        if settled:
            raise Problem(409, "entry_not_pending", f"Ledger entries are already settled: {', '.join(settled)}.")
        deferred = [row["id"] for row in rows if row["held"]]
        postable = [row for row in rows if not row["held"]]
        if not postable:
            raise Problem(409, "entries_on_hold", "All requested entries are paused for recompute.")
        total = sum((row["amount"] for row in postable), Decimal("0"))
        batch = st.batch_insert(conn, actor_id, key, requested, len(postable), total)
        if batch is None:
            raise Problem(409, "request_key_conflict", "Use a different idempotency key for this batch.")
        st.entries_post(conn, batch["id"], [row["id"] for row in postable])
        posted = st.entries_of_batch(conn, batch["id"])
        audit.record(conn, actor_id, "settlement.batch_posted", batch["id"], {
            "entries": len(postable), "total": str(total), "deferred": [str(i) for i in deferred],
        })
        return _batch_result(batch, posted, deferred)


def list_batches(limit, offset):
    with pool.connection() as conn:
        return st.batches_list(conn, limit, offset)


def batch_detail(batch_id):
    with pool.connection() as conn:
        batch = st.batch_by_id(conn, batch_id)
        if batch is None:
            raise Problem(404, "batch_missing", "Settlement batch was not found.")
        return _batch_result(batch, st.entries_of_batch(conn, batch_id), [])
