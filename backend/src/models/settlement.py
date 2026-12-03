from uuid import uuid4

from psycopg.types.json import Jsonb


# ---- 质检员与误判率 ----

def inspector_insert(conn, name):
    return conn.execute(
        "INSERT INTO inspectors(id,name) VALUES (%s,%s) ON CONFLICT(name) DO NOTHING "
        "RETURNING id,name,active,created_at",
        (uuid4(), name),
    ).fetchone()


def inspector_by_id(conn, inspector_id):
    return conn.execute(
        "SELECT id,name,active,created_at FROM inspectors WHERE id=%s AND active", (inspector_id,),
    ).fetchone()


def inspector_by_name_id(conn, name):
    row = conn.execute("SELECT id FROM inspectors WHERE name=%s", (name,)).fetchone()
    return row["id"] if row else None


def inspector_with_stats(conn, inspector_id):
    return conn.execute(
        """SELECT i.id, i.name, i.active, i.created_at,
                  COALESCE(s.samples,0) AS samples, COALESCE(s.errors,0) AS errors, s.misjudgment
        FROM inspectors i LEFT JOIN inspector_stats s ON s.inspector_id=i.id WHERE i.id=%s""",
        (inspector_id,),
    ).fetchone()


def inspectors_list(conn):
    return conn.execute(
        """SELECT i.id, i.name, i.active, i.created_at,
                  COALESCE(s.samples,0) AS samples, COALESCE(s.errors,0) AS errors, s.misjudgment
        FROM inspectors i LEFT JOIN inspector_stats s ON s.inspector_id=i.id ORDER BY i.name"""
    ).fetchall()


def stats_counts(conn, inspector_id):
    return conn.execute(
        """SELECT count(*) AS samples, count(*) FILTER (WHERE j.verdict<>a.verdict) AS errors
        FROM judgments j JOIN arbitrations a ON a.segment_id=j.segment_id
        WHERE j.inspector_id=%s""",
        (inspector_id,),
    ).fetchone()


def stats_for_update(conn, inspector_id):
    return conn.execute(
        "SELECT * FROM inspector_stats WHERE inspector_id=%s FOR UPDATE", (inspector_id,),
    ).fetchone()


def stats_upsert(conn, inspector_id, samples, errors, rate):
    conn.execute(
        """INSERT INTO inspector_stats(inspector_id,samples,errors,misjudgment) VALUES (%s,%s,%s,%s)
        ON CONFLICT(inspector_id) DO UPDATE SET samples=EXCLUDED.samples, errors=EXCLUDED.errors,
            misjudgment=EXCLUDED.misjudgment, updated_at=now()""",
        (inspector_id, samples, errors, rate),
    )


# ---- 片段 ----

def segment_insert(conn, batch, seq):
    return conn.execute(
        "INSERT INTO segments(id,batch,seq) VALUES (%s,%s,%s) ON CONFLICT(batch,seq) DO NOTHING "
        "RETURNING id,batch,seq,created_at",
        (uuid4(), batch, seq),
    ).fetchone()


def segment_by_id(conn, segment_id, lock=False):
    statement = "SELECT * FROM segments WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (segment_id,)).fetchone()


def segments_list(conn, batch, hold, limit, offset):
    query = """SELECT s.id, s.batch, s.seq, s.created_at,
            EXISTS(SELECT 1 FROM segment_holds h WHERE h.segment_id=s.id) AS hold,
            d.needs_recut, d.source, d.version
        FROM segments s LEFT JOIN determinations d ON d.segment_id=s.id"""
    clauses, args = [], []
    if batch is not None:
        clauses.append("s.batch=%s")
        args.append(batch)
    if hold is not None:
        clauses.append(("" if hold else "NOT ") + "EXISTS(SELECT 1 FROM segment_holds h WHERE h.segment_id=s.id)")
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY s.batch,s.seq LIMIT %s OFFSET %s"
    return conn.execute(query, (*args, limit, offset)).fetchall()


def segment_held(conn, segment_id):
    return conn.execute(
        "SELECT EXISTS(SELECT 1 FROM segment_holds WHERE segment_id=%s) AS held", (segment_id,),
    ).fetchone()["held"]


# ---- 初判与仲裁 ----

def judgment_get(conn, segment_id, inspector_id):
    return conn.execute(
        "SELECT * FROM judgments WHERE segment_id=%s AND inspector_id=%s", (segment_id, inspector_id),
    ).fetchone()


def judgment_insert(conn, segment_id, inspector_id, verdict):
    return conn.execute(
        "INSERT INTO judgments(segment_id,inspector_id,verdict) VALUES (%s,%s,%s) RETURNING *",
        (segment_id, inspector_id, verdict),
    ).fetchone()


def judgments_of_segment(conn, segment_id):
    return conn.execute(
        "SELECT * FROM judgments WHERE segment_id=%s ORDER BY inspector_id", (segment_id,),
    ).fetchall()


def judgments_with_rates(conn, segment_id):
    return conn.execute(
        """SELECT j.verdict, s.misjudgment
        FROM judgments j LEFT JOIN inspector_stats s ON s.inspector_id=j.inspector_id
        WHERE j.segment_id=%s ORDER BY j.inspector_id""",
        (segment_id,),
    ).fetchall()


def arbitration_get(conn, segment_id):
    return conn.execute("SELECT * FROM arbitrations WHERE segment_id=%s", (segment_id,)).fetchone()


def arbitration_upsert(conn, segment_id, verdict):
    return conn.execute(
        """INSERT INTO arbitrations(segment_id,verdict) VALUES (%s,%s)
        ON CONFLICT(segment_id) DO UPDATE SET verdict=EXCLUDED.verdict, updated_at=now()
        RETURNING *""",
        (segment_id, verdict),
    ).fetchone()


# ---- 当前判定 ----

def determination_get(conn, segment_id):
    return conn.execute("SELECT * FROM determinations WHERE segment_id=%s", (segment_id,)).fetchone()


def determination_for_update(conn, segment_id):
    return conn.execute("SELECT * FROM determinations WHERE segment_id=%s FOR UPDATE", (segment_id,)).fetchone()


def determination_insert(conn, segment_id, needs_recut, source):
    conn.execute(
        "INSERT INTO determinations(segment_id,needs_recut,source,version) VALUES (%s,%s,%s,1)",
        (segment_id, needs_recut, source),
    )


def determination_update(conn, segment_id, needs_recut, source, version):
    conn.execute(
        "UPDATE determinations SET needs_recut=%s, source=%s, version=%s, updated_at=now() WHERE segment_id=%s",
        (needs_recut, source, version, segment_id),
    )


# ---- 暂停入账 ----

def hold_merged_segments(conn, inspector_id):
    # 先按 id 顺序锁定相关片段,与入账事务的加锁顺序一致,保证并发时先生效者胜。
    conn.execute(
        """SELECT s.id FROM segments s
        JOIN judgments j ON j.segment_id=s.id AND j.inspector_id=%s
        JOIN determinations d ON d.segment_id=s.id AND d.source='merged'
        ORDER BY s.id FOR UPDATE OF s""",
        (inspector_id,),
    ).fetchall()
    conn.execute(
        """INSERT INTO segment_holds(segment_id,inspector_id)
        SELECT j.segment_id, %s FROM judgments j
        JOIN determinations d ON d.segment_id=j.segment_id AND d.source='merged'
        WHERE j.inspector_id=%s ON CONFLICT DO NOTHING""",
        (inspector_id, inspector_id),
    )


def holds_clear_inspector(conn, inspector_id):
    conn.execute("DELETE FROM segment_holds WHERE inspector_id=%s", (inspector_id,))


def holds_clear_segment(conn, segment_id):
    conn.execute("DELETE FROM segment_holds WHERE segment_id=%s", (segment_id,))


# ---- 入账明细与批次 ----

def entry_insert(conn, segment_id, version, kind, amount):
    return conn.execute(
        """INSERT INTO ledger_entries(id,segment_id,determination_version,kind,amount)
        VALUES (%s,%s,%s,%s,%s) RETURNING *""",
        (uuid4(), segment_id, version, kind, amount),
    ).fetchone()


def entries_withdraw_pending(conn, segment_id):
    conn.execute(
        "UPDATE ledger_entries SET state='withdrawn' WHERE segment_id=%s AND state='pending'",
        (segment_id,),
    )


def entries_posted_total(conn, segment_id):
    return conn.execute(
        "SELECT COALESCE(sum(amount),0) AS total FROM ledger_entries WHERE segment_id=%s AND state='posted'",
        (segment_id,),
    ).fetchone()["total"]


def entries_of_segment(conn, segment_id):
    return conn.execute(
        "SELECT * FROM ledger_entries WHERE segment_id=%s ORDER BY created_at,id", (segment_id,),
    ).fetchall()


def entries_list(conn, state, segment_id, limit, offset):
    query = "SELECT * FROM ledger_entries"
    clauses, args = [], []
    if state is not None:
        clauses.append("state=%s")
        args.append(state)
    if segment_id is not None:
        clauses.append("segment_id=%s")
        args.append(segment_id)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s"
    return conn.execute(query, (*args, limit, offset)).fetchall()


def entries_for_posting(conn, entry_ids):
    return conn.execute(
        """SELECT e.id, e.segment_id, e.amount, e.state,
                  EXISTS(SELECT 1 FROM segment_holds h WHERE h.segment_id=s.id) AS held
        FROM ledger_entries e JOIN segments s ON s.id=e.segment_id
        WHERE e.id = ANY(%s)
        ORDER BY s.id, e.id
        FOR UPDATE OF e, s""",
        (entry_ids,),
    ).fetchall()


def entries_post(conn, batch_id, entry_ids):
    conn.execute(
        "UPDATE ledger_entries SET state='posted', batch_id=%s, posted_at=now() "
        "WHERE id = ANY(%s) AND state='pending'",
        (batch_id, entry_ids),
    )


def entries_of_batch(conn, batch_id):
    return conn.execute(
        "SELECT * FROM ledger_entries WHERE batch_id=%s ORDER BY created_at,id", (batch_id,),
    ).fetchall()


def batch_insert(conn, actor, key, requested, count, total):
    return conn.execute(
        """INSERT INTO settlement_batches(id,created_by,request_key,requested,entry_count,total)
        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(created_by,request_key) DO NOTHING RETURNING *""",
        (uuid4(), actor, key, Jsonb(requested), count, total),
    ).fetchone()


def batch_by_key(conn, actor, key):
    return conn.execute(
        "SELECT * FROM settlement_batches WHERE created_by=%s AND request_key=%s", (actor, key),
    ).fetchone()


def batch_by_id(conn, batch_id):
    return conn.execute("SELECT * FROM settlement_batches WHERE id=%s", (batch_id,)).fetchone()


def batches_list(conn, limit, offset):
    return conn.execute(
        "SELECT * FROM settlement_batches ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


# ---- 重算作业 ----

def job_enqueue(conn, inspector_id):
    return conn.execute(
        """INSERT INTO recompute_jobs(id,inspector_id) VALUES (%s,%s)
        ON CONFLICT(inspector_id) WHERE state='queued' DO NOTHING RETURNING id""",
        (uuid4(), inspector_id),
    ).fetchone()


def job_claim(conn):
    job = conn.execute(
        """WITH candidate AS (
            SELECT id FROM recompute_jobs
            WHERE state='queued' OR (state='running' AND lease_until<now() AND attempts<3)
            ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 1
        ) UPDATE recompute_jobs j SET state='running', attempts=j.attempts+1, claim_token=%s,
            lease_until=now()+interval '3 minutes'
        FROM candidate c WHERE j.id=c.id RETURNING j.*""",
        (uuid4(),),
    ).fetchone()
    if job is None:
        conn.execute(
            """UPDATE recompute_jobs SET state='failed', failure='Worker lease expired three times.',
            finished_at=now(), claim_token=NULL, lease_until=NULL
            WHERE state='running' AND lease_until<now() AND attempts>=3"""
        )
    return job


def job_done(conn, job_id, claim_token):
    conn.execute(
        """UPDATE recompute_jobs SET state='done', claim_token=NULL, lease_until=NULL, finished_at=now()
        WHERE id=%s AND claim_token=%s AND state='running'""",
        (job_id, claim_token),
    )


def job_retry_or_fail(conn, job_id, claim_token, failure):
    conn.execute(
        """UPDATE recompute_jobs SET
            state = CASE WHEN attempts>=3 THEN 'failed' ELSE 'queued' END,
            claim_token=NULL, lease_until=NULL,
            finished_at = CASE WHEN attempts>=3 THEN now() ELSE NULL END,
            failure=%s
        WHERE id=%s AND claim_token=%s AND state='running'""",
        (failure, job_id, claim_token),
    )


def merged_segment_ids(conn, inspector_id):
    return [
        row["id"]
        for row in conn.execute(
            """SELECT s.id FROM segments s
            JOIN judgments j ON j.segment_id=s.id AND j.inspector_id=%s
            JOIN determinations d ON d.segment_id=s.id AND d.source='merged'
            ORDER BY s.id FOR UPDATE OF s""",
            (inspector_id,),
        ).fetchall()
    ]
