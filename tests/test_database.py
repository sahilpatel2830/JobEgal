import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from streamlit.testing.v1 import AppTest

from jobegal.config import Settings
from jobegal.db import make_engine
from jobegal.models import Base


@pytest.fixture
def migrated(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBEGAL_DB", str(tmp_path / "test.sqlite"))
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")
    engine = make_engine(Settings())
    yield cfg, engine
    engine.dispose()


def test_schema(migrated):
    cfg, engine = migrated
    command.upgrade(cfg, "head")
    command.check(cfg)
    assert set(inspect(engine).get_table_names()) == set(Base.metadata.tables) | {
        "alembic_version"
    }
    with engine.connect() as conn:
        for table in Base.metadata.sorted_tables:
            assert conn.execute(table.select()).first() is None
    command.downgrade(cfg, "base")
    assert not set(Base.metadata.tables).intersection(inspect(engine).get_table_names())
    command.upgrade(cfg, "head")


def test_constraints(migrated):
    _, engine = migrated
    with engine.begin() as conn:
        conn.execute(
            text("insert into scan_history(run_key,module) values ('test','test')")
        )
        with pytest.raises(IntegrityError):
            conn.execute(
                text("insert into scan_history(run_key,module) values ('test','test')")
            )
        for scan, cost in [(1, -1), (999, 0)]:
            with pytest.raises(IntegrityError):
                conn.execute(
                    text(
                        "insert into api_usage(scan_id,request_key,provider,operation,cost_usd_micros) values (:scan,'test','mock','test',:cost)"
                    ),
                    dict(scan=scan, cost=cost),
                )
        assert conn.execute(text("pragma foreign_keys")).scalar() == 1
        keys = inspect(conn).get_foreign_keys("jobs")
        assert any(
            key["referred_table"] == "career_pages"
            and key["constrained_columns"] == ["company_id", "career_page_id"]
            and key["referred_columns"] == ["company_id", "id"]
            for key in keys
        )


def test_dashboard(migrated):
    page = AppTest.from_file("../jobegal/dashboard.py").run(timeout=15)
    assert not page.exception and not page.error
    assert [item.value for item in page.metric] == ["0", "0", "0"]
