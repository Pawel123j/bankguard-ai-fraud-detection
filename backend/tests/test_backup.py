import sqlite3

import pytest
from app.backup import snapshot_database
from app.database import Base
from sqlalchemy import create_engine, inspect


def test_snapshot_includes_wal_and_can_bootstrap_again(tmp_path):
    source, backup = tmp_path / "live.db", tmp_path / "snapshot.db"
    engine = create_engine("sqlite:///" + str(source))
    Base.metadata.create_all(engine)
    engine.dispose()
    with sqlite3.connect(source) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE backup_fixture (value TEXT)")
        connection.execute("INSERT INTO backup_fixture VALUES ('saved notes')")
        connection.commit()
        snapshot_database(source, backup)
    with sqlite3.connect(backup) as restored:
        assert restored.execute("SELECT value FROM backup_fixture").fetchone() == ("saved notes",)
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    restored_engine = create_engine("sqlite:///" + str(backup))
    Base.metadata.create_all(restored_engine)
    Base.metadata.create_all(restored_engine)
    assert set(Base.metadata.tables) <= set(inspect(restored_engine).get_table_names())
    restored_engine.dispose()


def test_existing_destination_is_never_replaced(tmp_path):
    source, target = tmp_path / "source.db", tmp_path / "existing.db"
    sqlite3.connect(source).close()
    target.write_bytes(b"user-owned data")
    with pytest.raises(FileExistsError):
        snapshot_database(source, target)
    assert target.read_bytes() == b"user-owned data"


def test_missing_or_invalid_source_does_not_leave_snapshot(tmp_path):
    source, target = tmp_path / "missing.db", tmp_path / "snapshot.db"
    with pytest.raises(FileNotFoundError):
        snapshot_database(source, target)
    assert not target.exists()
    source.write_bytes(b"not a sqlite database")
    with pytest.raises(sqlite3.DatabaseError):
        snapshot_database(source, target)
    assert not target.exists()


def test_restored_snapshot_keeps_every_case_bound_to_its_transaction(tmp_path):
    """Restore = point the app at the snapshot. Cases must still reach the same
    transactions, with the analyst's work intact, and new rows must not collide."""
    from app import models
    from app.time_utils import utc_naive
    from sqlalchemy.orm import Session

    source, snapshot = tmp_path / "live.db", tmp_path / "restored.db"
    live = create_engine("sqlite:///" + str(source))
    Base.metadata.create_all(live)
    with live.connect() as connection:
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")

    def transaction(tx_id, level):
        return models.Transaction(
            transaction_id=tx_id, customer_id="C-SYN", amount=100.0, currency="USD", merchant="Shop",
            merchant_category="Groceries", country="Poland", city="Gdansk", channel="CARD",
            transaction_date=utc_naive("2026-03-01T10:00:00Z"), risk_score=70, risk_level=level,
            reasons=["Synthetic"], status="NEW")

    with Session(live) as db:
        # A row without a case first, so case ids and transaction ids differ (1 -> 2, 2 -> 3).
        db.add_all([transaction("SYN-1", "LOW"), transaction("SYN-2", "HIGH"), transaction("SYN-3", "CRITICAL")])
        db.flush()
        by_tx = {t.transaction_id: t for t in db.query(models.Transaction)}
        by_tx["SYN-2"].status = "ESCALATED"
        db.add_all([
            models.FraudCase(transaction_id=by_tx["SYN-2"].id, assigned_to="Tier 2", priority="HIGH",
                             status="INVESTIGATING", notes="Synthetic note", updated_by="analyst@example.com"),
            models.FraudCase(transaction_id=by_tx["SYN-3"].id, assigned_to="Tier 2", priority="CRITICAL",
                             status="NEW", notes="Auto-created"),
        ])
        db.commit()

    def relations(engine):
        with Session(engine) as db:
            return sorted((c.id, c.transaction.transaction_id, c.transaction.status, c.status, c.priority,
                           c.notes, c.updated_by) for c in db.query(models.FraudCase))

    expected = [(1, "SYN-2", "ESCALATED", "INVESTIGATING", "HIGH", "Synthetic note", "analyst@example.com"),
                (2, "SYN-3", "NEW", "NEW", "CRITICAL", "Auto-created", None)]
    assert relations(live) == expected
    with live.connect():  # snapshot while the live database is still open, WAL not checkpointed
        snapshot_database(source, snapshot)
    live.dispose()

    restored = create_engine("sqlite:///" + str(snapshot))
    Base.metadata.create_all(restored)  # what init_db does when the API starts on the copy
    assert relations(restored) == expected
    with restored.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
    with Session(restored) as db:
        db.add(transaction("SYN-4", "HIGH"))
        db.flush()
        new_tx = db.query(models.Transaction).filter_by(transaction_id="SYN-4").one()
        db.add(models.FraudCase(transaction_id=new_tx.id, assigned_to="Tier 2", priority="HIGH", status="NEW", notes=""))
        db.commit()
        new_case = db.query(models.FraudCase).filter_by(transaction_id=new_tx.id).one()
        assert (new_tx.id, new_case.id) == (4, 3)
    restored.dispose()
