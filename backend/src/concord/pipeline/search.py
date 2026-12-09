"""Find the protocol passages most relevant to a field.

Two rankings are combined with reciprocal rank fusion (RRF):
- keyword search (BM25): good at exact terms such as "ALT", "ULN", "Grade 3";
- search by meaning (embeddings, optional): finds "liver function abnormalities"
  for a field about ALT even without shared words.
Without an embedding model only BM25 is used.
"""

import math
import re

from rank_bm25 import BM25Okapi

from concord.llm import LLM
from concord.pipeline.protocol import Passage

_TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
_RRF_K = 60  # standard RRF constant: damps the advantage of the very top ranks


def tokenize(text: str) -> list[str]:
    """Lowercase word/number tokens for BM25 ("ALT > 3.0 x ULN" -> ["alt","3.0","x","uln"])."""
    return _TOKEN.findall(text.lower())


def _cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity of two vectors (0 when either is all zeros)."""
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def searchable(passages: list[Passage], exclude_sections: list[str]) -> list[Passage]:
    """Drop passages from sections that must never supply rules.

    Args:
        passages: All protocol passages.
        exclude_sections: Lowercase substrings of section headings to drop, e.g.
            "summary of changes" (an amendment's history quotes superseded limits).

    Returns:
        The passages to search, in their original order (ids unchanged).
    """
    banned = [s.lower() for s in exclude_sections if s.strip()]
    return [p for p in passages if not any(b in p.section.lower() for b in banned)]


class PassageIndex:
    """A searchable index over one protocol's passages.

    Args:
        passages: The protocol passages.
        llm: Used for embeddings when an embedding model is configured; None or an
            LLM whose `embed` returns None means keyword search only.
    """

    def __init__(self, passages: list[Passage], llm: LLM | None = None):
        self.passages = passages
        corpus = [tokenize(f"{p.section} {p.text}") for p in passages]
        self.bm25 = BM25Okapi(corpus) if passages else None
        self.llm = llm
        # Embed every passage once, up front (None when embeddings are off).
        self.vectors = (
            llm.embed([f"{p.section}\n{p.text}" for p in passages]) if llm and passages else None
        )

    def search(self, query: str, k: int = 5) -> list[Passage]:
        """The `k` passages most relevant to `query`, best first.

        Args:
            query: Field label, parameter and search terms joined together.
            k: How many passages to return.

        Returns:
            Up to k passages.
        """
        if not self.passages or self.bm25 is None:
            return []
        n = len(self.passages)
        fused = [0.0] * n

        # Ranking 1: BM25 keyword scores.
        scores = self.bm25.get_scores(tokenize(query))
        for rank, i in enumerate(sorted(range(n), key=lambda i: -scores[i])):
            fused[i] += 1 / (_RRF_K + rank + 1)

        # Ranking 2: embedding similarity, when available.
        if self.vectors and self.llm:
            qv = self.llm.embed([query])
            if qv:
                sims = [_cosine(qv[0], v) for v in self.vectors]
                for rank, i in enumerate(sorted(range(n), key=lambda i: -sims[i])):
                    fused[i] += 1 / (_RRF_K + rank + 1)

        best = sorted(range(n), key=lambda i: -fused[i])[:k]
        return [self.passages[i] for i in best]
