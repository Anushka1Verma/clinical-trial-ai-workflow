from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings. Read from environment variables prefixed CONCORD_ or from .env."""

    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="CONCORD_", extra="ignore", populate_by_name=True
    )

    database_url: str = "sqlite:///./concord.db"
    storage_dir: Path = Path("./storage")
    cors_origins: list[str] = ["http://localhost:5173"]

    worker_poll_seconds: float = 1.0
    job_max_attempts: int = 3
    sse_poll_seconds: float = 2.0

    # Stand-in for real sign-in until OIDC (e.g. Keycloak) is wired up.
    dev_user_email: str = "priya.nair@example.org"
    dev_user_name: str = "Priya Nair"

    # ------------------------------------------------------------ LLM (Ollama API)
    # Local Ollama: http://localhost:11434 (no key). Ollama Cloud: https://ollama.com + key.
    llm_base_url: str = "http://localhost:11434"
    llm_model: str = "glm-5.3-flash"
    # Read from OLLAMA_API_KEY (the name Ollama's docs use). Never logged.
    llm_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("OLLAMA_API_KEY", "CONCORD_LLM_API_KEY")
    )
    llm_timeout_seconds: float = 180.0
    # Send the JSON schema as Ollama's `format` (grammar-enforced output). Ollama Cloud
    # does not support it yet, so it is off there; the schema is always in the prompt too.
    llm_enforce_schema: bool = False
    # None = the model's default; True/False; or a level name such as "low" for gpt-oss.
    llm_think: bool | str | None = False
    llm_max_retries: int = 2  # extra attempts when the reply is not valid JSON for the schema
    # Context window in tokens sent as Ollama's num_ctx. 0 = the server's default.
    # Local Ollama defaults to 4096 on an 8 GB GPU, too small for 5 protocol passages
    # plus the schema, so set about 12288 for local models.
    llm_num_ctx: int = 0

    # Embeddings for search-by-meaning. Empty = keyword search (BM25) only.
    # Local example: "bge-m3" (run `ollama pull bge-m3`).
    embed_model: str = ""

    # ------------------------------------------------------------ Phase 1 tuning
    spec_batch_size: int = 60  # template items sent to the LLM per call
    discovery_batch_chars: int = 9000  # protocol text per field-discovery LLM call
    passage_max_chars: int = 2000  # protocol passages are merged up to this size
    extract_top_k: int = 5  # passages given to the LLM per field
    # Protocol sections never searched for rules (case-insensitive substrings of the
    # section heading). An amendment's summary of changes quotes old, superseded limits.
    search_exclude_sections: list[str] = [
        "summary of changes",
        "protocol amendment",
        "list of abbreviations",
    ]
    pdf_ocr: bool = False  # turn on for scanned protocols (slower)


@lru_cache
def get_settings() -> Settings:
    """The process-wide settings (cached; tests clear the cache to change them)."""
    return Settings()
