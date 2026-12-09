"""The one place that talks to the LLM server (Ollama: local, cloud, or vLLM later).

Everything else in the pipeline calls `LLM.chat_json(...)` with a Pydantic model
describing the answer it wants, and gets back a validated instance of that model.
Tests replace the client with a fake via `set_llm()`.
"""

import json
import logging
import re
from typing import Protocol, TypeVar
from urllib.parse import urlparse

from ollama import Client, ResponseError
from pydantic import BaseModel, ValidationError

from concord.config import Settings, get_settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """The LLM could not be reached or never produced a valid answer.

    Attributes:
        status_code: The HTTP status from the server when there was one (401 bad key,
            402 no credits, 404 unknown model, 429 rate limited), else None.
    """

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class LLM(Protocol):
    """What the pipeline needs from a language model."""

    def chat_json(self, system: str, user: str, schema: type[T]) -> T:
        """Ask a question and get an answer shaped like `schema`."""
        ...

    def embed(self, texts: list[str]) -> list[list[float]] | None:
        """Embedding vectors for `texts`, or None when no embedding model is configured."""
        ...


# Explains the HTTP statuses Ollama returns, so a failed job says what to do.
_STATUS_HINTS = {
    401: "the API key is missing or wrong (set OLLAMA_API_KEY in .env)",
    402: "the Ollama account needs usage credits or a plan",
    404: "the model name is wrong (see https://ollama.com/api/tags)",
    429: "the usage limit was reached; try again later",
}


def extract_json(text: str) -> str:
    """Pull the JSON object out of a model reply.

    Models sometimes wrap JSON in ```json fences or add a sentence before it,
    especially when the server cannot enforce the schema (Ollama Cloud).

    Args:
        text: The raw reply text.

    Returns:
        The substring from the first '{' to the last '}' (fences removed), or the
        stripped text unchanged when it contains no braces.
    """
    # Drop ```json ... ``` fences if present.
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL)
    if fenced:
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        return text.strip()
    return text[start : end + 1]


def schema_instructions(schema: type[BaseModel]) -> str:
    """The text appended to every system prompt describing the required JSON.

    Args:
        schema: The Pydantic model the answer must match.

    Returns:
        Instructions plus the model's JSON Schema, pretty-printed.
    """
    return (
        "\n\nReply with ONE JSON object only (no prose, no markdown fences) that matches "
        "this JSON Schema exactly:\n" + json.dumps(schema.model_json_schema(), indent=1)
    )


def sends_key(base_url: str) -> bool:
    """Whether the API key should be sent to `base_url`.

    Args:
        base_url: The configured LLM server address.

    Returns:
        True only for https://ollama.com (and its subdomains); a local server
        such as http://localhost:11434 never receives the cloud key.
    """
    host = urlparse(base_url).hostname or ""
    return base_url.startswith("https://") and (
        host == "ollama.com" or host.endswith(".ollama.com")
    )


class OllamaLLM:
    """LLM client for any server that speaks the Ollama API.

    Args:
        settings: Where to connect (llm_base_url), which model, the API key, and
            behaviour switches (llm_enforce_schema, llm_think, llm_max_retries).
        client: An `ollama.Client` to use instead of building one (tests).
    """

    def __init__(self, settings: Settings, client: Client | None = None):
        self.settings = settings
        headers = {}
        if settings.llm_api_key is not None and sends_key(settings.llm_base_url):
            # Ollama Cloud: Authorization: Bearer <key>. The key is never logged, and it
            # is only sent to ollama.com, never to a local or other server.
            headers["Authorization"] = "Bearer " + settings.llm_api_key.get_secret_value()
        self.client = client or Client(
            host=settings.llm_base_url, headers=headers, timeout=settings.llm_timeout_seconds
        )

    def chat_json(self, system: str, user: str, schema: type[T]) -> T:
        """Ask the model and validate its reply against `schema`, retrying if it is invalid.

        Args:
            system: The system prompt (role, rules). The JSON Schema is appended to it.
            user: The user message (the material to work on).
            schema: Pydantic model the reply must validate against.

        Returns:
            The validated reply.

        Raises:
            LLMError: The server returned an HTTP error, or every attempt produced
                JSON that did not match the schema.
        """
        s = self.settings
        messages = [
            {"role": "system", "content": system + schema_instructions(schema)},
            {"role": "user", "content": user},
        ]
        last_error = ""
        for attempt in range(1 + s.llm_max_retries):
            reply = self._chat(messages, schema)
            try:
                return schema.model_validate_json(extract_json(reply))
            except ValidationError as exc:
                # Show the model its mistake and ask again (temperature 0 would
                # otherwise repeat the same answer).
                last_error = str(exc)[:1500]
                log.warning("LLM reply did not match %s (attempt %d)", schema.__name__, attempt + 1)
                messages += [
                    {"role": "assistant", "content": reply},
                    {
                        "role": "user",
                        "content": "That reply was not valid for the schema:\n"
                        f"{last_error}\nReply again with corrected JSON only.",
                    },
                ]
        raise LLMError(f"No valid {schema.__name__} from the LLM: {last_error}")

    def _chat(self, messages: list[dict[str, str]], schema: type[BaseModel]) -> str:
        """Send one chat request and return the reply text.

        Args:
            messages: The conversation so far.
            schema: Sent as `format` only when llm_enforce_schema is on (local Ollama/vLLM).

        Returns:
            The assistant message content.

        Raises:
            LLMError: On any HTTP or connection error, with a hint for known statuses.
        """
        s = self.settings
        try:
            response = self.client.chat(
                model=s.llm_model,
                messages=messages,
                stream=False,
                think=s.llm_think,
                format=schema.model_json_schema() if s.llm_enforce_schema else None,
                options=self._options(),
            )
        except ResponseError as exc:
            hint = _STATUS_HINTS.get(exc.status_code, exc.error)
            raise LLMError(
                f"Ollama returned HTTP {exc.status_code}: {hint}", exc.status_code
            ) from exc
        except Exception as exc:  # connection refused, timeout, DNS ...
            raise LLMError(f"Could not reach the LLM at {s.llm_base_url}: {exc}") from exc
        return response.message.content or ""

    def _options(self) -> dict[str, int | float]:
        """Sampling options sent with every request.

        Returns:
            temperature 0 (same input -> same output, as far as possible) and, when
            llm_num_ctx is set, the context window size.
        """
        options: dict[str, int | float] = {"temperature": 0}
        if self.settings.llm_num_ctx > 0:
            options["num_ctx"] = self.settings.llm_num_ctx
        return options

    def embed(self, texts: list[str]) -> list[list[float]] | None:
        """Embed texts with `embed_model`, or return None when it is not configured.

        Args:
            texts: The strings to embed (passages or a query).

        Returns:
            One vector per text, or None (callers then use keyword search only).

        Raises:
            LLMError: The server rejected the request.
        """
        if not self.settings.embed_model or not texts:
            return None
        try:
            response = self.client.embed(model=self.settings.embed_model, input=texts)
        except ResponseError as exc:
            raise LLMError(f"Embedding failed: HTTP {exc.status_code}", exc.status_code) from exc
        return [list(v) for v in response.embeddings]


# ---------------------------------------------------------------- process-wide instance

_llm: LLM | None = None


def get_llm() -> LLM:
    """The LLM client used by the worker (built from settings on first use)."""
    global _llm
    if _llm is None:
        _llm = OllamaLLM(get_settings())
    return _llm


def set_llm(llm: LLM | None) -> None:
    """Replace the LLM client (tests pass a fake; None rebuilds from settings next time)."""
    global _llm
    _llm = llm


class _Ping(BaseModel):
    reply: str


def main() -> None:
    """Connection check: `python -m concord.llm` sends one request and prints the reply."""
    s = get_settings()
    print(f"Asking {s.llm_model} at {s.llm_base_url} ...")
    answer = get_llm().chat_json(
        "You are a connection test for a clinical-trial data pipeline.",
        "Say hello in one short sentence and name the model you are.",
        _Ping,
    )
    print("Reply:", answer.reply)


if __name__ == "__main__":
    main()
