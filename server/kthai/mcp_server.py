"""Read-only MCP server (stdio, JSON-RPC 2.0) for the KTH AI Teaching Advisor corpus.

Standard library only. The database is opened read-only; no tool writes,
stores or forwards anything. Tool arguments are not logged.
"""
from __future__ import annotations

import json
import sys
import traceback

from . import query
from .db import connect_readonly, default_db_path

SERVER_NAME = "kth-ai-teaching-advisor"
SERVER_VERSION = "0.1.0"
PROTOCOL = "2025-06-18"

INSTRUCTIONS = (
    "UNOFFICIAL PROTOTYPE pending KTH institutional validation. Read-only corpus of EU law, Swedish law, Swedish authority "
    "guidance and KTH governing documents and guidance on AI in higher education, with full texts, versions and provenance. "
    "Search with search_sources (results are grouped by legal status and filtered by date), read with get_document / "
    "get_provision, check dates with versions_at_date, relationships with trace_relations, provenance with get_provenance, "
    "and gaps/open questions/support functions with coverage_gaps. Inferred conflicts are analyst judgements. Never send "
    "student personal data to these tools."
)

DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$", "description": "Date (YYYY-MM-DD) at which validity is assessed. Default: today."}
LANG = {"type": "string", "enum": ["sv", "en"], "description": "Restrict to Swedish or English texts. Default: both."}
STATUS = ["binding-law", "binding-institutional", "institutional-guidance", "nonbinding-guidance", "draft", "informational"]
RO = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}

TOOLS = [
    {"name": "search_sources",
     "title": "Search sources and provisions",
     "description": ("Full-text search (Swedish and English, with bilingual expansion) over provisions in force at a date. Results are "
                     "grouped by authority tier (binding law → KTH requirements → KTH guidance → external guidance → drafts/news) "
                     "with version dates, supersession, and conflict flags. Wordings not yet in force are listed separately. "
                     "Use several focused queries, in both languages, rather than one long one."),
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Keywords or a short phrase; quote exact phrases."},
         "as_of": DATE, "language": LANG,
         "legal_status": {"type": "array", "items": {"type": "string", "enum": STATUS}, "description": "Only these tiers."},
         "doc_ids": {"type": "array", "items": {"type": "string"}, "description": "Only these documents."},
         "limit": {"type": "integer", "minimum": 1, "maximum": 40, "default": 12}},
         "required": ["query"], "additionalProperties": False},
     "annotations": RO},
    {"name": "get_document",
     "title": "Retrieve a document or section",
     "description": ("Metadata, the version applying at a date, its date basis and status, other versions, and either the full text "
                     "(paged with offset/max_chars), the table of contents (toc_only), or one section/provision by path "
                     "(e.g. art-5, annex-III, kap-6-par-18, sec-1.1)."),
     "inputSchema": {"type": "object", "properties": {
         "doc_id": {"type": "string"}, "as_of": DATE, "language": LANG,
         "version_id": {"type": "string", "description": "A specific (possibly historical) version."},
         "path": {"type": "string", "description": "Section or provision path from the table of contents."},
         "toc_only": {"type": "boolean", "default": False},
         "offset": {"type": "integer", "minimum": 0, "default": 0},
         "max_chars": {"type": "integer", "minimum": 1000, "maximum": 60000, "default": 30000}},
         "required": ["doc_id"], "additionalProperties": False},
     "annotations": RO},
    {"name": "get_provision",
     "title": "Retrieve a provision across versions",
     "description": ("All stored wordings of one provision (stable_id such as eu-ai-act:art-4 or se-hf:kap-6-par-18): the wording that "
                     "applies at the date, earlier and later wordings, and whether the text changed between versions."),
     "inputSchema": {"type": "object", "properties": {
         "stable_id": {"type": "string"}, "as_of": DATE, "language": LANG,
         "history": {"type": "boolean", "default": True, "description": "Include texts of non-applicable wordings."}},
         "required": ["stable_id"], "additionalProperties": False},
     "annotations": RO},
    {"name": "versions_at_date",
     "title": "Which versions apply at a date",
     "description": ("For one document (doc_id) or the whole corpus: which version applied on a date, which were not yet or no longer "
                     "in force, explicit replacements, and the AI Act/GDPR application schedule as it read on that date."),
     "inputSchema": {"type": "object", "properties": {"date": DATE, "doc_id": {"type": "string"}},
                     "required": ["date"], "additionalProperties": False},
     "annotations": RO},
    {"name": "trace_relations",
     "title": "Trace amendments, supersession, dependencies and conflicts",
     "description": ("Relations around a document (optionally one provision path): amends, supersedes, replaces-from-date, legal-basis, "
                     "implements, supplements, guidance-on, references, conflicts-with, tension-with. Each edge is labelled EXPLICIT "
                     "(stated by a source) or INFERRED (analyst judgement) with status verified/uncertain/rejected and evidence. Also "
                     "returns the statutory amendment register and application schedule."),
     "inputSchema": {"type": "object", "properties": {
         "doc_id": {"type": "string"}, "path": {"type": "string"},
         "depth": {"type": "integer", "minimum": 1, "maximum": 4, "default": 2},
         "types": {"type": "array", "items": {"type": "string"}}},
         "required": ["doc_id"], "additionalProperties": False},
     "annotations": RO},
    {"name": "get_provenance",
     "title": "Source provenance and verification status",
     "description": ("Issuer, registration number, access, reuse basis, verification status and note; for every version the source URL, "
                     "retrieval time, raw and text SHA-256, date basis, review status; recent fetch and change logs."),
     "inputSchema": {"type": "object", "properties": {"doc_id": {"type": "string"}, "version_id": {"type": "string"}},
                     "additionalProperties": False},
     "annotations": RO},
    {"name": "coverage_gaps",
     "title": "Corpus gaps, open questions and support functions",
     "description": ("Documents missing, not located or restricted; unresolved legal and institutional questions; relations awaiting "
                     "review; and KTH support functions to refer teachers to. Filter by a topic word (e.g. grading, copyright, "
                     "student-data, high-risk, principles)."),
     "inputSchema": {"type": "object", "properties": {"topic": {"type": "string"}, "include_collected": {"type": "boolean", "default": False}},
                     "additionalProperties": False},
     "annotations": RO},
    {"name": "list_sources",
     "title": "List documents in the corpus",
     "description": "Catalogue of documents with issuer, legal status, authority rank, languages and verification status.",
     "inputSchema": {"type": "object", "properties": {
         "issuer_level": {"type": "string", "enum": ["eu", "se-state", "se-agency", "sector", "kth-central", "kth-unit"]},
         "legal_status": {"type": "string", "enum": STATUS}, "topic": {"type": "string"}},
         "additionalProperties": False},
     "annotations": RO},
]

DISPATCH = {
    "search_sources": lambda con, a: query.search(con, a["query"], a.get("as_of"), a.get("language"), a.get("legal_status"), a.get("doc_ids"), limit=a.get("limit", 12)),
    "get_document": lambda con, a: query.get_document(con, a["doc_id"], a.get("as_of"), a.get("language"), a.get("version_id"), a.get("path"), a.get("offset", 0), a.get("max_chars", 30000), a.get("toc_only", False)),
    "get_provision": lambda con, a: query.get_provision(con, a["stable_id"], a.get("as_of"), a.get("language"), a.get("history", True)),
    "versions_at_date": lambda con, a: query.versions_at_date(con, a["date"], a.get("doc_id")),
    "trace_relations": lambda con, a: query.trace_relations(con, a["doc_id"], a.get("path"), a.get("depth", 2), a.get("types")),
    "get_provenance": lambda con, a: query.provenance(con, a.get("doc_id"), a.get("version_id")),
    "coverage_gaps": lambda con, a: query.coverage(con, a.get("topic"), a.get("include_collected", False)),
    "list_sources": lambda con, a: query.list_sources(con, a.get("issuer_level"), a.get("legal_status"), a.get("topic")),
}


def call_tool(con, name: str, args: dict) -> dict:
    if name not in DISPATCH:
        raise ValueError(f"unknown tool {name}")
    return DISPATCH[name](con, args or {})


def _result(id_, result):
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def _error(id_, code, msg):
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": msg}}


def handle(con, msg: dict) -> dict | None:
    method = msg.get("method")
    id_ = msg.get("id")
    if method == "initialize":
        return _result(id_, {"protocolVersion": msg.get("params", {}).get("protocolVersion", PROTOCOL),
                             "capabilities": {"tools": {"listChanged": False}},
                             "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                             "instructions": INSTRUCTIONS})
    if method in ("notifications/initialized", "notifications/cancelled") or (id_ is None and method and method.startswith("notifications/")):
        return None
    if method == "ping":
        return _result(id_, {})
    if method == "tools/list":
        return _result(id_, {"tools": TOOLS})
    if method == "tools/call":
        p = msg.get("params") or {}
        try:
            data = call_tool(con, p.get("name"), p.get("arguments") or {})
            return _result(id_, {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=1)}],
                                 "isError": False})
        except Exception as e:  # tool errors are results, not protocol errors
            return _result(id_, {"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True})
    if id_ is None:
        return None
    return _error(id_, -32601, f"method not found: {method}")


def main():
    con = connect_readonly(default_db_path())
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            sys.stdout.write(json.dumps(_error(None, -32700, "parse error")) + "\n")
            sys.stdout.flush()
            continue
        try:
            out = handle(con, msg)
        except Exception:
            traceback.print_exc(file=sys.stderr)
            out = _error(msg.get("id"), -32603, "internal error")
        if out is not None:
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
