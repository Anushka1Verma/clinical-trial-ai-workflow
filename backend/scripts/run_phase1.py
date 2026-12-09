"""Run the whole of Phase 1 on real files and write a readable report.

It drives the real app: the same HTTP API the frontend will call (in-process, through
FastAPI's TestClient) and the same worker code, with the real LLM and the real Docling
parser. Each run uses a fresh database under --out, so nothing touches concord.db.

Steps (the same as a person using the app):
    1. create a workflow and upload the protocol and lab feed, plus the optional CRF and
       SAP templates (left out with --no-templates)
    2. start Phase 1 -> the protocol is parsed and the LLM finds its lab-rule fields;
       the templates, if given, are matched in and add what the protocol lacks
    3. a reviewer edits and confirms the spec (here: replaced with the reviewed spec
       from the samples folder, unless --accept-draft)
    4. extraction (Docling + LLM + quote checks) and the consistency check run
    5. open tickets are listed; with --resolve-demo they are resolved with demo
       decisions so the validated dataset is written

Usage (from backend/, venv active):
    python scripts/run_phase1.py --protocol C:/path/Prot_000.pdf --local --resolve-demo

The parsed protocol is cached in --out/parsed_protocol.json (keyed by the PDF's
SHA-256), because Docling takes minutes on a long PDF; delete it to parse again.
"""

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = "/api/v1"


def parse_args() -> argparse.Namespace:
    """Command-line options."""
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--protocol", required=True, type=Path, help="Protocol PDF")
    p.add_argument(
        "--samples",
        type=Path,
        default=ROOT / "samples" / "apd334-302",
        help="Folder with crf_template.docx, sap_template.docx, lab_feed.csv, "
        "field_spec_reviewed.json",
    )
    p.add_argument(
        "--out",
        type=Path,
        default=ROOT / "runs" / "apd334-302",
        help="Where the database, files and report go (recreated each run)",
    )
    p.add_argument(
        "--local",
        action="store_true",
        help="Use local Ollama (http://localhost:11434) instead of .env's LLM",
    )
    p.add_argument("--model", default="qwen3:8b", help="Model for --local")
    p.add_argument(
        "--no-templates",
        action="store_true",
        help="Upload no CRF/SAP template: the protocol alone defines the fields",
    )
    p.add_argument(
        "--accept-draft",
        action="store_true",
        help="Confirm the LLM's draft spec as is (lab feed keys may not match)",
    )
    p.add_argument(
        "--resolve-demo",
        action="store_true",
        help="Resolve every ticket with a demo decision to reach the dataset",
    )
    return p.parse_args()


def configure_environment(args: argparse.Namespace) -> None:
    """Point the app at a fresh database and storage folder, and pick the LLM.

    Environment variables win over .env, so .env is never changed.
    """
    args.out.mkdir(parents=True, exist_ok=True)
    db = args.out / "demo.db"
    for f in (db, db.with_suffix(".db-wal"), db.with_suffix(".db-shm")):
        f.unlink(missing_ok=True)
    os.environ["CONCORD_DATABASE_URL"] = f"sqlite:///{db.as_posix()}"
    os.environ["CONCORD_STORAGE_DIR"] = str(args.out / "storage")
    if args.local:
        os.environ["CONCORD_LLM_BASE_URL"] = "http://localhost:11434"
        os.environ["CONCORD_LLM_MODEL"] = args.model
        os.environ["CONCORD_LLM_ENFORCE_SCHEMA"] = "true"
        os.environ.setdefault("CONCORD_LLM_NUM_CTX", "12288")
        os.environ.setdefault("CONCORD_LLM_TIMEOUT_SECONDS", "600")


class CachingParser:
    """Wraps the real Docling parser and caches its result per PDF hash.

    Args:
        inner: The real parser.
        cache: JSON file holding {"sha256", "passages", "document"}.
    """

    def __init__(self, inner, cache: Path):
        self.inner = inner
        self.cache = cache
        self.seconds = 0.0
        self.cached = False

    def parse(self, path: Path):
        """Return the cached parse when the PDF is unchanged, else parse and cache it."""
        from concord.pipeline.protocol import ParsedProtocol, Passage

        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if self.cache.exists():
            data = json.loads(self.cache.read_text(encoding="utf-8"))
            if data.get("sha256") == digest:
                self.cached = True
                return ParsedProtocol(
                    document=data["document"],
                    passages=[Passage(**p) for p in data["passages"]],
                )
        started = time.time()
        parsed = self.inner.parse(path)
        self.seconds = time.time() - started
        self.cache.write_text(
            json.dumps(
                {
                    "sha256": digest,
                    "passages": [vars(p) for p in parsed.passages],
                    "document": parsed.document,
                }
            ),
            encoding="utf-8",
        )
        return parsed


class TimedLLM:
    """Wraps the real LLM to count calls and time them (for the report)."""

    def __init__(self, inner):
        self.inner = inner
        self.calls = 0
        self.seconds = 0.0

    def chat_json(self, system, user, schema):
        """Forward to the real LLM, timing the call."""
        started = time.time()
        try:
            return self.inner.chat_json(system, user, schema)
        finally:
            self.calls += 1
            self.seconds += time.time() - started

    def embed(self, texts):
        """Forward to the real LLM."""
        return self.inner.embed(texts)


def pages(evidence: dict) -> str:
    """The page a rule was found on, plus pages where the same rule is repeated."""
    page = str(evidence.get("page", ""))
    also = evidence.get("also_on_pages") or []
    return page + (f" (also {', '.join(map(str, also))})" if also else "")


def rule_text(r: dict) -> str:
    """One rule as a short line, e.g. 'ALT > 3 xULN -> interrupt_dosing (screening)'."""
    if r is None:
        return "-"
    amount = f"{r['threshold']:g}"
    if r.get("threshold_high") is not None:
        amount += f"-{r['threshold_high']:g}"
    basis = r["threshold_basis"]
    amount += f" {r.get('unit') or ''}" if basis == "absolute" else f" {basis}"
    text = f"{r['parameter']} {r['comparator']} {amount.strip()} -> {r['action']}"
    if r.get("timepoint") and r["timepoint"] != "any":
        text += f" ({r['timepoint']})"
    if r.get("action_detail"):
        text += f"; {r['action_detail']}"
    return text


def main() -> None:
    """Run Phase 1 end to end and write report.md and the JSON outputs."""
    args = parse_args()
    configure_environment(args)
    sys.path.insert(0, str(ROOT / "src"))

    from fastapi.testclient import TestClient

    import concord.models  # noqa: F401  (registers tables)
    from concord import db, llm
    from concord.api.main import create_app
    from concord.config import get_settings
    from concord.contracts import FieldSpec
    from concord.pipeline import protocol
    from concord.pipeline.field_spec import same_field
    from concord.worker import run_until_idle

    get_settings.cache_clear()
    s = get_settings()
    engine = db.configure(s.database_url)
    db.Base.metadata.create_all(engine)

    parser = CachingParser(
        protocol.DoclingParser(ocr=s.pdf_ocr, max_chars=s.passage_max_chars),
        args.out / "parsed_protocol.json",
    )
    protocol.set_parser(parser)
    timed = TimedLLM(llm.OllamaLLM(s))
    llm.set_llm(timed)

    report: list[str] = [f"# Phase 1 run: {args.protocol.name}", ""]
    report.append(f"- LLM: `{s.llm_model}` at `{s.llm_base_url}`")
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{time.time() - t0:6.0f}s] {msg}", flush=True)

    def drain(c, wf_id: int) -> None:
        """Run worker jobs until the workflow stops running.

        A failed job is retried after a back-off delay, which run_until_idle does not
        wait for, so this keeps polling while the workflow is still running.
        """
        while True:
            run_until_idle()
            status = c.get(f"{API}/workflows/{wf_id}").json()["status"]
            if status != "running":
                return
            log("waiting for a retried job ...")
            time.sleep(5)

    with TestClient(create_app()) as c:
        # 1. Workflow and uploads.
        wf = c.post(
            f"{API}/workflows",
            json={"protocol_number": "APD334-302", "title": "ELEVATE UC 12 (demo run)"},
        ).json()
        wf_id = wf["id"]
        uploads = {"protocol": args.protocol, "lab_feed": args.samples / "lab_feed.csv"}
        if not args.no_templates:
            uploads["crf_template"] = args.samples / "crf_template.docx"
            uploads["sap_template"] = args.samples / "sap_template.docx"
        for kind, path in uploads.items():
            r = c.put(
                f"{API}/workflows/{wf_id}/files/{kind}",
                files={"file": (path.name, path.read_bytes())},
            )
            r.raise_for_status()
        log(f"workflow {wf_id} created; uploaded {', '.join(uploads)}")

        # 2. Field spec draft.
        c.post(f"{API}/workflows/{wf_id}/start").raise_for_status()
        log("parsing the protocol and finding its fields with the LLM ...")
        drain(c, wf_id)
        wf = c.get(f"{API}/workflows/{wf_id}").json()
        if wf["status"] == "failed":
            sys.exit(f"Field spec failed: {wf}")
        draft = c.get(f"{API}/workflows/{wf_id}/field-spec").json()["fields"]
        log(f"draft has {len(draft)} fields ({timed.calls} LLM calls, {timed.seconds:.0f}s)")
        origins = ("protocol", "both", "template")
        found = {o: sum(f["found_in"] == o for f in draft) for o in origins}
        report += [
            "",
            "## 1. Field spec drafted from the protocol"
            + ("" if args.no_templates else " (templates matched in)"),
            "",
            f"Templates uploaded: {'no' if args.no_templates else 'CRF and SAP'}. "
            f"Fields: {found['protocol'] + found['both']} found in the protocol "
            f"({found['both']} of them also asked for by a template), "
            f"{found['template']} asked for only by a template.",
            "",
            "| key | test | timepoint | found in | protocol location | template location |",
            "|---|---|---|---|---|---|",
        ]
        report += [
            f"| `{f['key']}` | {f['parameter']} | {f['timepoint']} | {f['found_in']} | "
            f"{f['protocol_location']} | {f['template_location']} |"
            for f in draft
        ]

        # 3. Review and confirm.
        reviewed = json.loads((args.samples / "field_spec_reviewed.json").read_text("utf-8"))
        if not args.accept_draft:
            c.put(f"{API}/workflows/{wf_id}/field-spec", json=reviewed).raise_for_status()
            report += [
                "",
                f"Reviewer replaced the draft with the reviewed spec "
                f"({len(reviewed['fields'])} fields; see field_spec_reviewed.json).",
            ]
            drafted = [FieldSpec.model_validate(f) for f in draft]
            missed = [
                f["key"]
                for f in reviewed["fields"]
                if not any(same_field(FieldSpec.model_validate(f), d) for d in drafted)
            ]
            report.append(
                f"The draft found {len(reviewed['fields']) - len(missed)} of the "
                f"{len(reviewed['fields'])} reviewed fields. Missing from the draft: "
                f"{', '.join(missed) or 'none'}."
            )
        c.post(f"{API}/workflows/{wf_id}/field-spec/confirm").raise_for_status()
        calls_before = timed.calls
        log("spec confirmed; extracting rules (protocol already parsed) ...")
        drain(c, wf_id)
        wf = c.get(f"{API}/workflows/{wf_id}").json()
        log(
            f"extraction + check done: stage={wf['stage']} status={wf['status']} "
            f"({timed.calls - calls_before} LLM calls)"
        )
        if wf["status"] == "failed":
            jobs = c.get(f"{API}/workflows/{wf_id}/events").json()
            sys.exit(f"Run failed: {json.dumps(jobs[-3:], indent=1)}")

        passages = json.loads((args.out / "parsed_protocol.json").read_text("utf-8"))["passages"]
        report += [
            "",
            "## 2. Protocol parsing",
            "",
            f"- {len(passages)} passages"
            + (" (from cache)" if parser.cached else f" (Docling, {parser.seconds:.0f}s)"),
        ]

        # 4. Extracted rules.
        extracted = c.get(f"{API}/workflows/{wf_id}/extracted").json()
        report += [
            "",
            "## 3. Rules found in the protocol",
            "",
            "| field | rule | verified | page | quote / note |",
            "|---|---|---|---|---|",
        ]
        for e in extracted:
            if e["source"] != "protocol":
                continue
            ev = e.get("evidence") or {}
            quote = (ev.get("quote") or "").replace("|", "/").replace("\n", " ")[:140]
            if ev.get("normalized"):
                quote += "<br>*code: " + "; ".join(ev["normalized"]) + "*"
            report.append(
                f"| `{e['field_key']}` | {rule_text(e['rule'])} | "
                f"{'yes' if e['verified'] else '**no**'} | {pages(ev)} | "
                f"{quote}{' — ' + e['note'] if e.get('note') else ''} |"
            )

        # 5. Consistency outcome per field.
        fields = c.get(f"{API}/workflows/{wf_id}/fields").json()
        tickets = c.get(f"{API}/workflows/{wf_id}/tickets").json()
        report += ["", "## 4. Consistency check", "", "| field | status |", "|---|---|"]
        status = {f["field_key"]: f["status"] for f in fields}
        status |= {t["field_key"]: f"ticket: {t['reason']}" for t in tickets}
        report += [f"| `{k}` | {v} |" for k, v in status.items()]
        report += ["", f"## 5. Tickets ({len(tickets)})", ""]
        for t in tickets:
            report.append(f"### `{t['field_key']}`: {t['reason']}")
            report.append("")
            report.append(
                "Protocol: "
                + (
                    "; ".join(
                        rule_text(r["rule"]) + ("" if r.get("verified", True) else " [unverified]")
                        for r in t["protocol_rules"]
                    )
                    or "none"
                )
            )
            report.append("")
            report.append(
                "Lab feed: "
                + (
                    "; ".join(rule_text(r["rule"] if "rule" in r else r) for r in t["lab_rules"])
                    or "none"
                )
            )
            if t["differences"]:
                report.append("")
                report += [
                    f"- {d['part']}: protocol `{d['protocol']}` vs lab `{d['lab']}`"
                    for d in t["differences"]
                ]
            report.append("")
        log(f"{len(tickets)} tickets open")

        # 6. Demo review decisions.
        if args.resolve_demo and tickets:
            report += ["## 6. Review decisions (demo)", ""]
            for t in tickets:
                verified = [r for r in t["protocol_rules"] if r.get("verified", True)]
                if t["reason"] == "rule_mismatch" and verified:
                    body = {
                        "action": "use_protocol",
                        "reason": "Protocol Amendment 3.0 is the source of truth.",
                    }
                elif t["reason"] == "missing_in_lab_feed" and verified:
                    body = {
                        "action": "use_protocol",
                        "reason": "Rule is in the protocol; lab feed to be updated.",
                    }
                else:
                    body = {
                        "action": "bypass",
                        "reason": "Not stated in the protocol; left empty for query.",
                    }
                r = c.post(f"{API}/tickets/{t['id']}/resolve", json=body)
                report.append(
                    f"- `{t['field_key']}`: {body['action']} "
                    f"({'ok' if r.status_code == 200 else r.text})"
                )
            wf = c.get(f"{API}/workflows/{wf_id}").json()
            log(f"after review: stage={wf['stage']} status={wf['status']}")

        # 7. Dataset.
        r = c.get(f"{API}/workflows/{wf_id}/dataset")
        if r.status_code == 200:
            data = r.json()
            (args.out / "validated_dataset.json").write_text(
                json.dumps(data, indent=2), encoding="utf-8"
            )
            report += [
                "",
                "## 7. Validated dataset",
                "",
                f"Summary: `{json.dumps(data['summary'])}` (full file: validated_dataset.json)",
            ]
        else:
            preview = c.get(f"{API}/workflows/{wf_id}/dataset/preview").json()
            report += [
                "",
                "## 7. Validated dataset",
                "",
                f"Not written yet (tickets open). Preview summary: "
                f"`{json.dumps(preview['summary'])}`",
            ]

    report += [
        "",
        "## Timing",
        "",
        f"- total {time.time() - t0:.0f}s, {timed.calls} LLM calls taking {timed.seconds:.0f}s",
    ]
    (args.out / "report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    log(f"report written to {args.out / 'report.md'}")


if __name__ == "__main__":
    main()
