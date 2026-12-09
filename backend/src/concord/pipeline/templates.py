"""Read the optional CRF and SAP .docx templates into numbered items the LLM can look at.

No AI here: this walks the Word document in reading order and turns every
paragraph and every table row into a `TemplateItem` that remembers where it
came from (template, heading, table/row). The field spec builder then sends
these items to the LLM and asks which of them ask for a lab rule; those are matched
against the fields found in the protocol (field_spec.combine).
"""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from docx.document import Document as DocxDocument
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from concord.contracts import TemplateSource


class TemplateError(ValueError):
    """The file is not a readable .docx template."""


@dataclass(frozen=True)
class TemplateItem:
    """One piece of a template: a paragraph or a table row.

    Attributes:
        id: Number shown to the LLM; unique across both templates.
        source: Which template it came from (crf or sap).
        location: Human-readable place, e.g. "Table 2, row 3".
        heading: The heading path above it, e.g. "6 Safety > 6.2 Laboratory".
        text: The text of the paragraph, or the row's cells joined with " | ".
    """

    id: int
    source: TemplateSource
    location: str
    heading: str
    text: str

    def render(self) -> str:
        """The one-line form sent to the LLM: `[id] CRF > heading > location: text`."""
        where = " > ".join(p for p in (self.source.value.upper(), self.heading, self.location) if p)
        return f"[{self.id}] {where}: {self.text}"


def _blocks(parent) -> Iterator[Paragraph | Table]:  # noqa: ANN001 - python-docx element
    """Yield paragraphs and tables in document order, including inside content controls.

    Args:
        parent: A python-docx Document (or anything with `.element.body`).

    Yields:
        Paragraph and Table objects, in the order they appear in the file.
    """
    body = parent.element.body

    def walk(element):  # noqa: ANN001, ANN202
        for child in element.iterchildren():
            if child.tag == qn("w:p"):
                yield Paragraph(child, parent)
            elif child.tag == qn("w:tbl"):
                yield Table(child, parent)
            elif child.tag == qn("w:sdt"):
                # Block-level content control (common in form templates): look inside.
                content = child.find(qn("w:sdtContent"))
                if content is not None:
                    yield from walk(content)

    yield from walk(body)


def _heading_level(paragraph: Paragraph) -> int | None:
    """The heading level of a paragraph (Title = 0, Heading 1 = 1, ...), or None."""
    style = (paragraph.style.name if paragraph.style is not None else "") or ""
    if style == "Title":
        return 0
    if style.startswith("Heading"):
        digits = "".join(ch for ch in style if ch.isdigit())
        return int(digits) if digits else 1
    return None


def _row_text(cells: list[str]) -> str:
    """Join a table row's cells, dropping repeats produced by merged cells."""
    out: list[str] = []
    for text in cells:
        text = " ".join(text.split())
        if text and (not out or out[-1] != text):
            out.append(text)
    return " | ".join(out)


def read_docx_template(path: Path, source: TemplateSource, start_id: int = 1) -> list[TemplateItem]:
    """Turn a .docx template into numbered items.

    Args:
        path: The .docx file.
        source: Which template this is (crf or sap); stored on every item.
        start_id: The id given to the first item (so ids stay unique across templates).

    Returns:
        Items for every non-empty paragraph and table row, in reading order.
        Headings are not items themselves; they become each item's `heading`.

    Raises:
        TemplateError: The file cannot be opened as a Word document.
    """
    try:
        doc: DocxDocument = Document(str(path))
    except Exception as exc:  # python-docx raises several types for bad files
        raise TemplateError(f"{path.name} is not a readable .docx file: {exc}") from exc

    items: list[TemplateItem] = []
    headings: list[tuple[int, str]] = []  # stack of (level, text)
    table_no = 0
    next_id = start_id

    def add(location: str, text: str) -> None:
        """Append an item at the current heading with the next id."""
        nonlocal next_id
        heading = " > ".join(t for _, t in headings)
        items.append(TemplateItem(next_id, source, location, heading, text))
        next_id += 1

    for block in _blocks(doc):
        if isinstance(block, Paragraph):
            text = " ".join(block.text.split())
            if not text:
                continue
            level = _heading_level(block)
            if level is not None:
                # A heading closes every heading at the same or deeper level.
                while headings and headings[-1][0] >= level:
                    headings.pop()
                headings.append((level, text))
            else:
                add("", text)
        else:
            table_no += 1
            rows = block.rows
            header = _row_text([c.text for c in rows[0].cells]) if rows else ""
            for r, row in enumerate(rows, start=1):
                text = _row_text([c.text for c in row.cells])
                if not text:
                    continue
                # Give each data row its column names, so "| 3 | ____ |" makes sense alone.
                if r > 1 and header:
                    text = f"{text}  (columns: {header})"
                add(f"Table {table_no}, row {r}", text)
    return items


def read_templates(crf_path: Path | None, sap_path: Path | None) -> list[TemplateItem]:
    """Read the templates that were given into one numbered list (CRF first, then SAP).

    Args:
        crf_path: The CRF template (.docx), or None when there is none.
        sap_path: The SAP template (.docx), or None when there is none.

    Returns:
        All items; ids run on from the CRF into the SAP. Empty when neither is given.
    """
    crf = read_docx_template(crf_path, TemplateSource.CRF) if crf_path else []
    sap = (
        read_docx_template(sap_path, TemplateSource.SAP, start_id=len(crf) + 1) if sap_path else []
    )
    return crf + sap
