ALTER TABLE users DROP CONSTRAINT users_role_check;
ALTER TABLE users ADD CONSTRAINT users_role_check
    CHECK (role IN ('analyst','reviewer','reader','inspector','settler'));

CREATE TABLE inspectors (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE segments (
    id uuid PRIMARY KEY,
    batch text NOT NULL,
    seq integer NOT NULL CHECK (seq BETWEEN 0 AND 1000000),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (batch, seq)
);

CREATE TABLE judgments (
    segment_id uuid NOT NULL REFERENCES segments(id),
    inspector_id uuid NOT NULL REFERENCES inspectors(id),
    verdict text NOT NULL CHECK (verdict IN ('pass','recut')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (segment_id, inspector_id)
);

CREATE TABLE arbitrations (
    segment_id uuid PRIMARY KEY REFERENCES segments(id),
    verdict text NOT NULL CHECK (verdict IN ('pass','recut')),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE inspector_stats (
    inspector_id uuid PRIMARY KEY REFERENCES inspectors(id),
    samples integer NOT NULL CHECK (samples >= 0),
    errors integer NOT NULL CHECK (errors >= 0 AND errors <= samples),
    misjudgment numeric(6,4) NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE determinations (
    segment_id uuid PRIMARY KEY REFERENCES segments(id),
    needs_recut boolean NOT NULL,
    source text NOT NULL CHECK (source IN ('merged','arbitration')),
    version integer NOT NULL CHECK (version >= 1),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE segment_holds (
    segment_id uuid NOT NULL REFERENCES segments(id),
    inspector_id uuid NOT NULL REFERENCES inspectors(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (segment_id, inspector_id)
);

CREATE TABLE settlement_batches (
    id uuid PRIMARY KEY,
    created_by uuid NOT NULL REFERENCES users(id),
    request_key text,
    requested jsonb NOT NULL,
    entry_count integer NOT NULL CHECK (entry_count >= 0),
    total numeric(12,2) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (created_by, request_key)
);

CREATE TABLE ledger_entries (
    id uuid PRIMARY KEY,
    segment_id uuid NOT NULL REFERENCES segments(id),
    determination_version integer NOT NULL CHECK (determination_version >= 1),
    kind text NOT NULL CHECK (kind IN ('deduction','adjustment')),
    amount numeric(12,2) NOT NULL CHECK (amount <> 0),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','posted','withdrawn')),
    batch_id uuid REFERENCES settlement_batches(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    posted_at timestamptz,
    CHECK ((state='posted') = (batch_id IS NOT NULL AND posted_at IS NOT NULL))
);

CREATE TABLE recompute_jobs (
    id uuid PRIMARY KEY,
    inspector_id uuid NOT NULL REFERENCES inspectors(id),
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','done','failed')),
    attempts integer NOT NULL DEFAULT 0,
    claim_token uuid,
    lease_until timestamptz,
    failure text,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    CHECK ((state='running') = (lease_until IS NOT NULL AND claim_token IS NOT NULL)),
    CHECK ((state IN ('done','failed')) = (finished_at IS NOT NULL))
);

CREATE UNIQUE INDEX ledger_one_pending ON ledger_entries(segment_id) WHERE state='pending';
CREATE INDEX ledger_state ON ledger_entries(state, id);
CREATE INDEX ledger_batch ON ledger_entries(batch_id);
CREATE UNIQUE INDEX recompute_queued ON recompute_jobs(inspector_id) WHERE state='queued';
CREATE INDEX recompute_dispatch ON recompute_jobs(state, created_at, id) WHERE state IN ('queued','running');
CREATE INDEX judgments_inspector ON judgments(inspector_id);
CREATE INDEX holds_inspector ON segment_holds(inspector_id);
