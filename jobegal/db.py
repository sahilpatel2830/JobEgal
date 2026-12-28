from sqlalchemy import URL, create_engine, event
from sqlalchemy.engine import Engine

from jobegal.config import Settings


def make_engine(settings: Settings) -> Engine:
    engine = create_engine(
        URL.create("sqlite", database=str(settings.jobegal_db.resolve())),
        hide_parameters=True,
    )

    @event.listens_for(engine, "connect")
    def enforce_constraints(connection, record):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA secure_delete=ON")

    return engine
