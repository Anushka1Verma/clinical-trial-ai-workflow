import pytest
from fastapi.testclient import TestClient

from concord import db, llm
from concord.config import get_settings
from concord.pipeline import protocol


class NoNetworkLLM:
    """Default LLM in tests: any call fails loudly, so no test ever reaches Ollama."""

    def chat_json(self, system, user, schema):
        raise AssertionError("This test did not install a fake LLM (use the fake_llm fixture).")

    def embed(self, texts):
        return None


@pytest.fixture(autouse=True)
def _isolate_services():
    """Every test starts with the no-network LLM and no parser, and is reset afterwards."""
    llm.set_llm(NoNetworkLLM())
    protocol.set_parser(None)
    yield
    llm.set_llm(None)
    protocol.set_parser(None)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("CONCORD_DATABASE_URL", f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    monkeypatch.setenv("CONCORD_STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.setenv("CONCORD_EMBED_MODEL", "")
    # Never use the developer's real LLM settings or key in tests.
    monkeypatch.setenv("OLLAMA_API_KEY", "test-key")
    monkeypatch.setenv("CONCORD_LLM_BASE_URL", "http://127.0.0.1:9")
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


@pytest.fixture
def engine(settings):
    import concord.models  # noqa: F401  (registers tables)

    eng = db.configure(settings.database_url)
    db.Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def client(engine):
    from concord.api.main import create_app

    with TestClient(create_app()) as c:
        yield c
