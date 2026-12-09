"""Protocol PDF -> structured JSON -> passages.

Docling converts the PDF into a structured document (sections, paragraphs, tables,
each with its page number). That document is saved as JSON for the audit trail,
and also cut into `Passage`s: section-sized pieces of text that search.py can rank
and extraction.py can show to the LLM.

Docling is an optional install (it pulls PyTorch): `pip install -e ".[docling]"`.
Tests use a fake parser through `set_parser()`.
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

log = logging.getLogger(__name__)


class ProtocolParseError(RuntimeError):
    """The protocol PDF could not be converted."""


@dataclass(frozen=True)
class Passage:
    """A piece of the protocol shown to the LLM as one unit.

    Attributes:
        id: Number used in prompts and evidence ("passage 12").
        text: The passage text (tables are flattened to text by Docling).
        section: The heading path, e.g. "6 Safety > 6.2 Hepatic toxicity".
        pages: The PDF page numbers the text comes from (1-based).
    """

    id: int
    text: str
    section: str = ""
    pages: list[int] = field(default_factory=list)

    def render(self) -> str:
        """How the passage appears in an LLM prompt."""
        pages = (
            f"pages {self.pages[0]}-{self.pages[-1]}"
            if len(self.pages) > 1
            else (f"page {self.pages[0]}" if self.pages else "page ?")
        )
        return f"[passage {self.id}] (section: {self.section or '-'}; {pages})\n{self.text}"


@dataclass
class ParsedProtocol:
    """The result of parsing a protocol PDF.

    Attributes:
        document: The full structured document as JSON-ready data (saved as an artifact).
        passages: The document cut into passages, in reading order.
    """

    document: dict[str, Any]
    passages: list[Passage]


class ProtocolParser(Protocol):
    """Anything that can turn a protocol PDF into a ParsedProtocol."""

    def parse(self, path: Path) -> ParsedProtocol:
        """Parse the PDF at `path`."""
        ...


def merge_chunks(chunks: list[tuple[str, str, list[int]]], max_chars: int) -> list[Passage]:
    """Join small consecutive chunks of the same section, and split very long ones.

    Docling's chunker yields one chunk per paragraph/table, which is too small to
    carry context (a threshold sentence often sits next to its action sentence).

    Args:
        chunks: (text, section, pages) per chunk, in reading order.
        max_chars: Target maximum passage length.

    Returns:
        Passages numbered from 1.
    """
    merged: list[tuple[str, str, list[int]]] = []
    for text, section, pages in chunks:
        text = text.strip()
        if not text:
            continue
        if merged and merged[-1][1] == section and len(merged[-1][0]) + len(text) < max_chars:
            prev_text, _, prev_pages = merged[-1]
            merged[-1] = (prev_text + "\n" + text, section, sorted(set(prev_pages) | set(pages)))
        else:
            merged.append((text, section, list(pages)))

    passages: list[Passage] = []
    for text, section, pages in merged:
        # Split oversize text at line or sentence boundaries.
        while len(text) > max_chars * 1.5:
            cut = max(text.rfind("\n", 0, max_chars), text.rfind(". ", 0, max_chars))
            cut = cut + 1 if cut > max_chars // 2 else max_chars
            passages.append(Passage(len(passages) + 1, text[:cut].strip(), section, pages))
            text = text[cut:]
        passages.append(Passage(len(passages) + 1, text.strip(), section, pages))
    return passages


class DoclingParser:
    """Protocol parser built on Docling (layout analysis + table structure).

    Args:
        ocr: Run OCR on page images; needed for scanned PDFs, slower otherwise.
        max_chars: Target maximum passage length.
    """

    def __init__(self, ocr: bool = False, max_chars: int = 2000):
        self.ocr = ocr
        self.max_chars = max_chars
        self._converter = None  # created on first use; loading the models is slow

    def _get_converter(self):  # noqa: ANN202 - docling type imported lazily
        """Build the Docling converter once (imports Docling only when needed)."""
        if self._converter is None:
            try:
                from docling.datamodel.base_models import InputFormat
                from docling.datamodel.pipeline_options import PdfPipelineOptions
                from docling.document_converter import DocumentConverter, PdfFormatOption
            except ImportError as exc:
                raise ProtocolParseError(
                    'Docling is not installed. Run: pip install -e ".[docling]"'
                ) from exc
            options = PdfPipelineOptions(do_ocr=self.ocr, do_table_structure=True)
            self._converter = DocumentConverter(
                format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
            )
        return self._converter

    def parse(self, path: Path) -> ParsedProtocol:
        """Convert the PDF and cut it into passages.

        Args:
            path: The protocol PDF.

        Returns:
            The Docling document as a dict, and its passages.

        Raises:
            ProtocolParseError: Docling is missing or the PDF could not be converted.
        """
        from docling.chunking import HierarchicalChunker

        try:
            result = self._get_converter().convert(str(path))
        except ProtocolParseError:
            raise
        except Exception as exc:
            raise ProtocolParseError(f"Could not convert {path.name}: {exc}") from exc
        doc = result.document

        chunks: list[tuple[str, str, list[int]]] = []
        for chunk in HierarchicalChunker().chunk(dl_doc=doc):
            section = " > ".join(chunk.meta.headings or [])
            pages = sorted(
                {prov.page_no for item in chunk.meta.doc_items for prov in (item.prov or [])}
            )
            chunks.append((chunk.text, section, pages))
        passages = merge_chunks(chunks, self.max_chars)
        log.info("Parsed %s: %d chunks -> %d passages", path.name, len(chunks), len(passages))
        return ParsedProtocol(document=doc.export_to_dict(), passages=passages)


# ---------------------------------------------------------------- process-wide instance

_parser: ProtocolParser | None = None


def get_parser() -> ProtocolParser:
    """The protocol parser used by the worker (Docling, configured from settings)."""
    global _parser
    if _parser is None:
        from concord.config import get_settings

        s = get_settings()
        _parser = DoclingParser(ocr=s.pdf_ocr, max_chars=s.passage_max_chars)
    return _parser


def set_parser(parser: ProtocolParser | None) -> None:
    """Replace the parser (tests pass a fake; None rebuilds from settings next time)."""
    global _parser
    _parser = parser
