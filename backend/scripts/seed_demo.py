"""Create the three local accounts and deterministic observations once."""
import json

from src.config import settings
from src.database import pool
from src.domain.contract import SAMPLE_FILE
from src.domain.fixture import sample_rows
from src.enums import Role
from src.models import datasets, users
from src.models import settlement as settlement_models
from src.schemas.datasets import DatasetInput
from src.security import password_digest
from src.services.datasets import prepare


def seed():
    if len(settings.demo_password) < 12:
        raise RuntimeError("Set DEMO_PASSWORD before seeding.")
    rows, checksum = prepare(DatasetInput(name=SAMPLE_FILE, rows=sample_rows()))
    with pool.connection() as conn:
        for role in Role:
            if users.by_username(conn, role.value) is None:
                users.insert(conn, role.value, role.value, password_digest(settings.demo_password))
        for name in ("qc-lin", "qc-zhao"):
            settlement_models.inspector_insert(conn, name)
        datasets.insert(conn, SAMPLE_FILE, checksum, rows, None)
        return conn.execute(
            "SELECT (SELECT count(*) FROM users) AS users, (SELECT count(*) FROM datasets) AS datasets"
        ).fetchone()


if __name__ == "__main__":
    pool.open(wait=True)
    try:
        print(json.dumps(seed()))
    finally:
        pool.close()
