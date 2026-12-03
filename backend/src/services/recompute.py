"""晚到仲裁触发的重算作业:按最新误判率重合并相关片段,完成后解除暂停。"""
import logging

from src.database import pool
from src.models import audit
from src.models import settlement as st
from src.services.settlement import _merged_verdict, _set_determination


logger = logging.getLogger(__name__)


def process_one():
    with pool.connection() as conn:
        job = st.job_claim(conn)
        if job is None:
            return False
    try:
        with pool.connection() as conn:
            # 锁定误判率行,与仲裁记录串行,保证读到的是最新误判率。
            st.stats_for_update(conn, job["inspector_id"])
            segment_ids = st.merged_segment_ids(conn, job["inspector_id"])
            flipped = 0
            for segment_id in segment_ids:
                if _set_determination(conn, segment_id, _merged_verdict(conn, segment_id), "merged"):
                    flipped += 1
            st.holds_clear_inspector(conn, job["inspector_id"])
            st.job_done(conn, job["id"], job["claim_token"])
            audit.record(conn, None, "settlement.recomputed", job["inspector_id"], {
                "job": str(job["id"]), "segments": len(segment_ids), "flipped": flipped,
            })
    except Exception:
        logger.exception("Recompute job %s failed", job["id"])
        with pool.connection() as conn:
            st.job_retry_or_fail(conn, job["id"], job["claim_token"], "Recompute failed. Worker will retry.")
    return True
