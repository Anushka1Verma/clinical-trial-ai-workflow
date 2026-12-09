from collections.abc import Iterator

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from concord.config import get_settings


class Base(DeclarativeBase):
    pass


def make_engine(url: str) -> Engine:
    """Create a SQLAlchemy engine; for SQLite, enable WAL and foreign keys on every connection.

    Args:
        url: Database URL, e.g. sqlite:///./concord.db.

    Returns:
        The engine.
    """
    is_sqlite = url.startswith("sqlite")
    kwargs = {"connect_args": {"check_same_thread": False, "timeout": 30}} if is_sqlite else {}
    engine = create_engine(url, **kwargs)
    if is_sqlite:
        # The API and the worker are separate processes sharing one file:
        # WAL lets them read and write at the same time.
        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):
            """Per-connection SQLite settings: foreign keys on, WAL journal, busy timeout."""
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

    return engine


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def configure(url: str | None = None) -> Engine:
    """Create the engine and session factory. Called lazily, or explicitly by tests."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = make_engine(url or get_settings().database_url)
    _session_factory = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def session_factory() -> sessionmaker[Session]:
    """The sessionmaker bound to the configured engine (configuring it on first use)."""
    if _session_factory is None:
        configure()
    assert _session_factory is not None
    return _session_factory


def get_session() -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed afterwards."""
    with session_factory()() as session:
        yield session
