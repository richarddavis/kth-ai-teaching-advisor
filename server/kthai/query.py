"""Read-only retrieval over the corpus: search, documents, provisions, dates,
relations, provenance and coverage. Every function takes an open read-only
connection and returns plain JSON-serialisable data.

Temporal rule: a version applies at date D when it is approved and
effective_from <= D < effective_to. A version without effective_from is known
only from its publication date, or else its retrieval date; earlier
applicability is reported as unknown, never assumed. A provision with
valid_from/valid_to (statutory wordings that start or stop on a date) is
filtered the same way. Supersession is reported only from explicit relations;
a newer date alone never makes one document replace another.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3

from .db import LEGAL_STATUS

TIER_NAMES = {
    "binding-law": "Legal requirements (binding legislation)",
    "binding-institutional": "KTH requirements (formal decisions, regulations, guidelines)",
    "institutional-guidance": "KTH guidance and recommendations (not formally decided)",
    "nonbinding-guidance": "External guidance (authorities, EU bodies; non-binding)",
    "draft": "Drafts (not adopted)",
    "informational": "News, reports and background (not normative)",
}

SUPERSEDING = ("supersedes", "repeals", "replaces-from-date")
CONFLICT = ("conflicts-with", "tension-with")

STOP = set("""
ai genai
a an and are as at be by can could do does for from has have how i if in into is it its may me might must my no not of on or our
shall should so than that the their them there these they this to use used using was we what when where which who will with would you your
about any also be been being both each else ever every get got make more most much other some such then very via
och att det som en ett är för på med av till den de om har inte kan jag vi du man vad hur får ska skall eller men så
från vid när detta denna dessa då där var vilka vilken vilket min mitt mina sin sitt sina hos under efter över utan mig dig oss er
""".split())

# Bilingual expansion so a Swedish question finds English sources and vice versa.
SYNONYMS = {
    "ai-förordningen": ["ai act", "2024/1689", "förordning om artificiell intelligens"],
    "ai act": ["ai-förordningen", "2024/1689"],
    "personuppgifter": ["personal data", "personuppgift"],
    "personal data": ["personuppgifter"],
    "gdpr": ["dataskyddsförordningen", "2016/679", "personal data", "personuppgifter"],
    "dataskydd": ["data protection", "gdpr"],
    "examination": ["exam", "tentamen", "examinator", "assessment", "prov"],
    "exam": ["examination", "tentamen", "prov"],
    "tentamen": ["exam", "examination"],
    "bedömning": ["assessment", "grading", "betyg"],
    "grading": ["betyg", "bedömning", "betygssättning", "assessment", "examinator"],
    "grade": ["betyg", "grading"],
    "betyg": ["grading", "grade", "betygssättning"],
    "assessment": ["bedömning", "examination", "betyg"],
    "återkoppling": ["feedback"],
    "feedback": ["återkoppling"],
    "upphovsrätt": ["copyright"],
    "copyright": ["upphovsrätt"],
    "sekretess": ["secrecy", "confidentiality"],
    "secrecy": ["sekretess"],
    "fusk": ["cheating", "vilseleda", "disciplinära", "otillåten"],
    "cheating": ["fusk", "vilseleda", "disciplinära", "prohibited use", "otillåten"],
    "plagiarism": ["plagiering"],
    "plagiering": ["plagiarism"],
    "disciplin": ["disciplinary", "disciplinära", "avstängning"],
    "högrisk": ["high-risk", "annex iii"],
    "high-risk": ["högrisk", "annex iii", "bilaga iii"],
    "student": ["studenter", "studerande", "students"],
    "studenter": ["students", "student"],
    "lärare": ["teacher", "teachers", "examinator"],
    "teacher": ["lärare", "examiner"],
    "konto": ["account", "accounts"],
    "account": ["konto", "inloggning"],
    "obligatorisk": ["mandatory", "require", "kräva"],
    "mandatory": ["obligatorisk", "require", "kräva"],
    "require": ["kräva", "mandatory"],
    "copilot": ["copilot chat"],
    "chatgpt": ["chatgpt edu"],
    "godkända": ["approved"],
    "approved": ["godkända", "godkänd"],
    "tools": ["verktyg", "tjänster"],
    "verktyg": ["tools", "tjänster"],
    "services": ["tjänster"],
    "tjänster": ["services"],
    "allmän handling": ["official document", "allmänna handlingar"],
    "transparency": ["transparens", "transparent"],
    "transparens": ["transparency"],
    "emotion": ["känslo", "emotion recognition"],
    "proctoring": ["övervakning", "monitoring", "detecting prohibited behaviour"],
    "automatiserat": ["automated decision", "automatiserat beslutsfattande"],
    "automated": ["automatiserat", "automated decision"],
    "detection": ["upptäcka", "detector"],
    "principer": ["principles"],
    "principles": ["principer"],
    "literacy": ["ai-kunnighet", "kunnighet"],
    "agent": ["agenter", "agents", "agentic"],
}


def today() -> str:
    return dt.date.today().isoformat()


def _date(d: str | None) -> str:
    if not d:
        return today()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        raise ValueError("dates must be YYYY-MM-DD")
    return d


def _j(s):
    try:
        return json.loads(s) if s else None
    except Exception:
        return s


# ---------------------------------------------------------------- version applicability

def _known_from(v) -> str:
    return v["effective_from"] or v["published_date"] or v["retrieved_at"][:10]


def version_status(v, at: str) -> dict:
    """Classify a version at a date."""
    if v["review_status"] != "approved":
        return {"applies": False, "reason": f"version is {v['review_status']} (not approved by an administrator)"}
    start = v["effective_from"]
    end = v["effective_to"]
    if start and at < start:
        return {"applies": False, "reason": f"not yet in force (from {start})", "future": True}
    if end and at >= end:
        return {"applies": False, "reason": f"no longer in force (until {end})", "past": True}
    if not start:
        kf = _known_from(v)
        if at < kf:
            return {"applies": False, "unknown": True,
                    "reason": f"no effective date in source; text known only from {kf}. Whether it applied on {at} is unknown."}
        return {"applies": True, "certainty": "known-from-publication-or-retrieval",
                "note": f"No formal effective date; text known from {kf}."}
    return {"applies": True, "certainty": "dated"}


def applicable_versions(con, at: str, doc_id: str | None = None, language: str | None = None) -> dict[tuple, sqlite3.Row]:
    """Return {(doc_id, language): version row} for the version applying at `at`."""
    q = "SELECT * FROM versions WHERE review_status='approved'"
    args: list = []
    if doc_id:
        q += " AND doc_id=?"
        args.append(doc_id)
    if language:
        q += " AND language=?"
        args.append(language)
    best: dict[tuple, sqlite3.Row] = {}
    for v in con.execute(q, args):
        st = version_status(v, at)
        if not st["applies"]:
            continue
        key = (v["doc_id"], v["language"])
        cur = best.get(key)
        if cur is None or (_known_from(v), v["created_at"]) > (_known_from(cur), cur["created_at"]):
            best[key] = v
    return best


def _superseded(con, doc_id: str, at: str) -> list[dict]:
    rows = con.execute(
        "SELECT * FROM relations WHERE to_doc=? AND to_path='' AND rel_type IN ('supersedes','repeals','replaces-from-date') "
        "AND basis='explicit' AND status='verified'", (doc_id,)).fetchall()
    return [{"by": r["from_doc"], "type": r["rel_type"], "effective_date": r["effective_date"],
             "in_effect_at_date": (r["effective_date"] or "0000") <= at} for r in rows]


def _conflicts(con, doc_id: str, path: str | None = None) -> list[dict]:
    """Conflicts touching a document, or a provision when `path` is given
    (a relation about one provision is not reported on the document's other provisions)."""
    rows = con.execute(
        "SELECT * FROM relations WHERE (from_doc=? OR to_doc=?) AND rel_type IN ('conflicts-with','tension-with') AND status!='rejected'",
        (doc_id, doc_id)).fetchall()
    out = []
    for r in rows:
        own_path = r["from_path"] if r["from_doc"] == doc_id else r["to_path"]
        if path is not None and own_path and not (path == own_path or path.startswith(own_path + "-")):
            continue
        out.append({"rel_id": r["rel_id"], "with": (r["to_doc"] + (":" + r["to_path"] if r["to_path"] else "")) if r["from_doc"] == doc_id
                    else (r["from_doc"] + (":" + r["from_path"] if r["from_path"] else "")),
                    "type": r["rel_type"], "basis": r["basis"], "status": r["status"],
                    "label": "INFERRED (not stated by any source)" if r["basis"] == "inferred" else "explicit"})
    return out


def cite_url(d, v=None, lang: str | None = None) -> str | None:
    """A stable human-readable address for citations."""
    ids = _j(d["identifiers"]) or {}
    lang = lang or (v["language"] if v is not None else "en")
    if ids.get("celex"):
        return f"https://eur-lex.europa.eu/legal-content/{'SV' if lang == 'sv' else 'EN'}/TXT/?uri=CELEX:{ids['celex']}"
    if ids.get("sfs"):
        return f"https://rkrattsbaser.gov.se/sfst?bet={ids['sfs']}"
    return v["source_url"] if v is not None else None


def _doc_brief(d) -> dict:
    return {"doc_id": d["doc_id"], "title": d["title"], "issuer": d["issuer"], "doc_type": d["doc_type"],
            "legal_status": d["legal_status"], "authority_rank": d["authority_rank"],
            "registration_number": d["registration_number"], "access": d["access"],
            "verification_status": d["verification_status"]}


# ---------------------------------------------------------------- search

def _fts_query(text: str) -> str:
    phrases = re.findall(r'"([^"]+)"', text)
    rest = re.sub(r'"[^"]+"', " ", text).lower()
    groups: list[list[str]] = []
    for p in phrases:
        groups.append([p])
    low = " " + rest + " "
    for key, syns in SYNONYMS.items():
        if " " in key and f" {key} " in low:
            groups.append([key] + syns)
            low = low.replace(f" {key} ", " ")
    for tok in re.findall(r"[0-9a-zåäöéü][0-9a-zåäöéü/\-:]*", low):
        tok = tok.strip("-:/")
        if len(tok) < 2 or tok in STOP:
            continue
        g = [tok] + SYNONYMS.get(tok, [])
        groups.append(g)
    if not groups:
        raise ValueError("query has no searchable terms")
    terms = []
    seen = set()
    for g in groups:
        for t in g:
            t = t.replace('"', "")
            if t in seen:
                continue
            seen.add(t)
            if re.fullmatch(r"[0-9a-zåäöéü]+", t) and len(t) >= 4:
                terms.append(f'"{t}"*')
            else:
                terms.append(f'"{t}"')
    return " OR ".join(terms)


def search(con, query: str, as_of: str | None = None, language: str | None = None,
           legal_status: list[str] | None = None, doc_ids: list[str] | None = None,
           include_not_in_force: bool = True, limit: int = 12, per_doc: int = 3) -> dict:
    at = _date(as_of)
    fts = _fts_query(query)
    appl = applicable_versions(con, at, language=language)
    appl_ids = {v["version_id"] for v in appl.values()}
    rows = con.execute(
        "SELECT p.*, bm25(provisions_fts, 4.0, 2.0, 1.0) AS score, "
        "snippet(provisions_fts, 2, '«', '»', ' … ', 40) AS snip "
        "FROM provisions_fts JOIN provisions p ON p.rowid = provisions_fts.rowid "
        "WHERE provisions_fts MATCH ? ORDER BY score LIMIT 1500", (fts,)).fetchall()
    docs = {d["doc_id"]: d for d in con.execute("SELECT * FROM documents")}
    vers = {}
    by_doc: dict[str, int] = {}
    current, upcoming, excluded = [], [], {"historical_or_pending_versions": 0, "provision_not_in_force": 0}
    for r in rows:
        d = docs[r["doc_id"]]
        if legal_status and d["legal_status"] not in legal_status:
            continue
        if doc_ids and r["doc_id"] not in doc_ids:
            continue
        if language and r["language"] != language:
            continue
        v = vers.get(r["version_id"]) or con.execute("SELECT * FROM versions WHERE version_id=?", (r["version_id"],)).fetchone()
        vers[r["version_id"]] = v
        st = version_status(v, at)
        bucket = None
        if r["version_id"] in appl_ids:
            if r["valid_from"] and at < r["valid_from"]:
                bucket = "upcoming"
            elif r["valid_to"] and at >= r["valid_to"]:
                excluded["provision_not_in_force"] += 1
                continue
            else:
                bucket = "current"
        elif st.get("future") and v["review_status"] == "approved":
            bucket = "upcoming"
        else:
            excluded["historical_or_pending_versions"] += 1
            continue
        key = (bucket, r["doc_id"])
        if by_doc.get(key, 0) >= per_doc:
            continue
        by_doc[key] = by_doc.get(key, 0) + 1
        hit = {
            "stable_id": r["stable_id"], "prov_uid": r["prov_uid"], "label": r["label"], "heading": r["heading"],
            "language": r["language"], "snippet": re.sub(r"\s+", " ", r["snip"]),
            "doc_id": r["doc_id"], "title": d["title"], "issuer": d["issuer"], "legal_status": d["legal_status"],
            "authority_rank": d["authority_rank"], "verification_status": d["verification_status"],
            "version_label": v["version_label"], "version_effective_from": v["effective_from"],
            "version_effective_to": v["effective_to"], "cite_url": cite_url(d, v), "source_url": v["source_url"],
            "relevance": round(-r["score"], 2),
        }
        if r["valid_from"] or r["valid_to"]:
            hit["provision_valid"] = {"from": r["valid_from"], "to": r["valid_to"]}
        if st.get("certainty") == "known-from-publication-or-retrieval":
            hit["date_caveat"] = st["note"]
        sup = _superseded(con, r["doc_id"], at)
        if sup:
            hit["superseded"] = sup
        conf = _conflicts(con, r["doc_id"], r["path"])
        if conf:
            hit["conflicts"] = conf
        if bucket == "upcoming":
            hit["applies_from"] = r["valid_from"] or v["effective_from"]
            if include_not_in_force:
                upcoming.append(hit)
        else:
            current.append(hit)
    tiers: dict[str, list] = {}
    for h in current:
        tiers.setdefault(h["legal_status"], []).append(h)
    per_tier = max(3, limit // 2)
    grouped = []
    for ls in LEGAL_STATUS:
        hs = tiers.get(ls, [])[:per_tier]
        if hs:
            grouped.append({"tier": ls, "tier_meaning": TIER_NAMES[ls], "hits": hs})
    return {
        "query": query, "as_of": at, "fts_query": fts,
        "results_by_authority": grouped,
        "not_yet_in_force": upcoming[:6],
        "excluded": excluded,
        "note": ("Results are grouped by legal status, then ranked by text relevance. Check 'superseded', 'conflicts' "
                 "(INFERRED conflicts are analyst judgements, not statements in the sources) and 'date_caveat' before relying on a hit."),
    }


# ---------------------------------------------------------------- documents and provisions

def get_document(con, doc_id: str, as_of: str | None = None, language: str | None = None,
                 version_id: str | None = None, path: str | None = None,
                 offset: int = 0, max_chars: int = 30000, toc_only: bool = False) -> dict:
    d = con.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
    if not d:
        raise ValueError(f"unknown doc_id {doc_id}; use list_sources or search_sources")
    at = _date(as_of)
    if version_id:
        v = con.execute("SELECT * FROM versions WHERE version_id=? AND doc_id=?", (version_id, doc_id)).fetchone()
        if not v:
            raise ValueError("version_id not found for this document")
    else:
        appl = applicable_versions(con, at, doc_id)
        cands = [appl[k] for k in appl if not language or k[1] == language]
        if not cands:
            allv = con.execute("SELECT * FROM versions WHERE doc_id=? AND review_status='approved' "
                               + ("AND language=? " if language else "") + "ORDER BY created_at",
                               (doc_id, language) if language else (doc_id,)).fetchall()
            if not allv:
                raise ValueError("no approved version in that language")
            v = allv[0]
            no_appl = f"No version of this document is known to apply on {at}; returning {v['version_id']} with its status."
        else:
            cands.sort(key=lambda x: (x["language"] != "sv" if not language else False))
            v = cands[0]
            no_appl = None
    st = version_status(v, at)
    out = {"document": {**_doc_brief(d), "title_alt": d["title_alt"], "scope": d["scope"], "applicability": d["applicability"],
                        "legal_basis": d["legal_basis"], "topics": _j(d["topics"]), "identifiers": _j(d["identifiers"]),
                        "verification_note": d["verification_note"], "reuse_basis": d["reuse_basis"]},
           "version": {"version_id": v["version_id"], "language": v["language"], "label": v["version_label"],
                       "cite_url": cite_url(d, v), "source_url": v["source_url"], "retrieved_at": v["retrieved_at"], "published": v["published_date"],
                       "adopted": v["adopted_date"], "effective_from": v["effective_from"], "effective_to": v["effective_to"],
                       "amended_through": v["amended_through"], "date_basis": _j(v["date_basis"]),
                       "review_status": v["review_status"], "status_at_date": st},
           "as_of": at,
           "other_versions": [dict(version_id=o["version_id"], language=o["language"], label=o["version_label"],
                                   effective_from=o["effective_from"], effective_to=o["effective_to"], review_status=o["review_status"])
                              for o in con.execute("SELECT * FROM versions WHERE doc_id=? AND version_id!=? ORDER BY language, created_at", (doc_id, v["version_id"]))]}
    if not version_id and no_appl:
        out["warning"] = no_appl
    sup = _superseded(con, doc_id, at)
    if sup:
        out["superseded"] = sup
    provs = con.execute("SELECT path, label, heading, kind, valid_from, valid_to, length(text) AS n FROM provisions WHERE version_id=? ORDER BY ordinal", (v["version_id"],)).fetchall()
    if path:
        p = con.execute("SELECT * FROM provisions WHERE version_id=? AND (path=? OR path LIKE ?) ORDER BY ordinal", (v["version_id"], path, path + "-%")).fetchall()
        if not p:
            raise ValueError(f"path {path} not in this version; see table of contents via toc_only=true")
        out["provisions"] = [{"stable_id": x["stable_id"], "label": x["label"], "heading": x["heading"], "valid_from": x["valid_from"],
                              "valid_to": x["valid_to"], "text": x["text"]} for x in p]
        return out
    out["table_of_contents"] = [{"path": p["path"], "label": p["label"], "heading": p["heading"], "chars": p["n"],
                                 **({"valid_from": p["valid_from"]} if p["valid_from"] else {}),
                                 **({"valid_to": p["valid_to"]} if p["valid_to"] else {})} for p in provs]
    if not toc_only:
        text = v["text"]
        out["text"] = text[offset: offset + max_chars]
        out["text_range"] = {"offset": offset, "returned": len(out["text"]), "total_chars": len(text),
                             "next_offset": offset + max_chars if offset + max_chars < len(text) else None}
        if len(provs) > 60:
            out.pop("table_of_contents")
            out["table_of_contents_note"] = f"{len(provs)} provisions; call with toc_only=true to list them or path=... for one."
    return out


def get_provision(con, stable_id: str, as_of: str | None = None, language: str | None = None, history: bool = True) -> dict:
    at = _date(as_of)
    rows = con.execute("SELECT p.*, v.effective_from, v.effective_to, v.review_status, v.version_label, v.source_url, v.published_date, v.retrieved_at, v.created_at AS vcreated "
                       "FROM provisions p JOIN versions v ON v.version_id=p.version_id WHERE p.stable_id=? OR p.stable_id LIKE ? "
                       "ORDER BY p.language, v.created_at", (stable_id, stable_id + "-from-%")).fetchall()
    if not rows:
        raise ValueError(f"no provision {stable_id}; use get_document(toc_only=true) to find paths")
    doc_id = rows[0]["doc_id"]
    appl = applicable_versions(con, at, doc_id)
    appl_ids = {v["version_id"] for v in appl.values()}
    applicable = []
    others = []
    for r in rows:
        if language and r["language"] != language:
            continue
        in_window = not ((r["valid_from"] and at < r["valid_from"]) or (r["valid_to"] and at >= r["valid_to"]))
        item = {"stable_id": r["stable_id"], "prov_uid": r["prov_uid"], "language": r["language"], "label": r["label"],
                "heading": r["heading"], "version_label": r["version_label"], "version_effective_from": r["effective_from"],
                "version_effective_to": r["effective_to"], "provision_valid_from": r["valid_from"], "provision_valid_to": r["valid_to"],
                "review_status": r["review_status"], "sha256": r["sha256"], "source_url": r["source_url"]}
        if r["version_id"] in appl_ids and in_window:
            applicable.append({**item, "text": r["text"]})
        else:
            reason = "version not applicable at date" if r["version_id"] not in appl_ids else "wording not in force at date"
            others.append({**item, "why_not_applicable": reason, **({"text": r["text"]} if history else {})})
    out = {"stable_id": stable_id, "as_of": at, "document": _doc_brief(con.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()),
           "applicable": applicable, "other_wordings": others}
    shas = {r["sha256"] for r in rows if r["language"] == (language or rows[0]["language"])}
    out["changed_between_versions"] = len(shas) > 1
    if not applicable:
        out["warning"] = f"No wording of {stable_id} is known to apply on {at}."
    return out


# ---------------------------------------------------------------- dates

def versions_at_date(con, date: str, doc_id: str | None = None) -> dict:
    at = _date(date)
    q = "SELECT * FROM versions" + (" WHERE doc_id=?" if doc_id else "") + " ORDER BY doc_id, language, created_at"
    rows = con.execute(q, (doc_id,) if doc_id else ()).fetchall()
    docs = {d["doc_id"]: d for d in con.execute("SELECT * FROM documents")}
    per_doc: dict[str, dict] = {}
    for v in rows:
        st = version_status(v, at)
        e = per_doc.setdefault(v["doc_id"], {"doc_id": v["doc_id"], "title": docs[v["doc_id"]]["title"],
                                              "legal_status": docs[v["doc_id"]]["legal_status"], "versions": []})
        e["versions"].append({"version_id": v["version_id"], "language": v["language"], "label": v["version_label"],
                              "effective_from": v["effective_from"], "effective_to": v["effective_to"],
                              "review_status": v["review_status"], "applies": st["applies"], "reason": st.get("reason") or st.get("note")})
    for e in per_doc.values():
        flags = [x["applies"] for x in e["versions"]]
        unknown = any("unknown" in (x["reason"] or "") for x in e["versions"])
        e["verdict"] = "applies" if any(flags) else ("unknown" if unknown else "not in force")
        sup = _superseded(con, e["doc_id"], at)
        if sup:
            e["superseded"] = sup
            if any(s["in_effect_at_date"] for s in sup):
                e["verdict"] += " (explicitly replaced at this date)"
    sched = con.execute("SELECT * FROM schedule WHERE (? IS NULL OR doc_id=?) AND (valid_from IS NULL OR valid_from<=?) AND (valid_to IS NULL OR ?<valid_to) ORDER BY doc_id, applies_from",
                        (doc_id, doc_id, at, at)).fetchall()
    out = {"date": at, "documents": list(per_doc.values()) if doc_id else
           [{k: e[k] for k in ("doc_id", "title", "legal_status", "verdict")} | ({"superseded": e["superseded"]} if "superseded" in e else {}) for e in per_doc.values()]}
    if sched:
        out["application_schedule_in_force_at_date"] = [
            {"doc_id": s["doc_id"], "provisions": s["provisions"], "applies_from": s["applies_from"],
             "applying_on_date": s["applies_from"] <= at, "description": s["description"], "source": s["source_stable_id"]} for s in sched]
    out["note"] = ("'unknown' means the source gives no effective date and the text was first collected after the date asked about. "
                   "Application-schedule rows are the version of the schedule that was law on that date.")
    return out


# ---------------------------------------------------------------- relations

def trace_relations(con, doc_id: str, path: str | None = None, depth: int = 2, types: list[str] | None = None) -> dict:
    if not con.execute("SELECT 1 FROM documents WHERE doc_id=?", (doc_id,)).fetchone():
        raise ValueError(f"unknown doc_id {doc_id}")
    seen_rel = set()
    frontier = {doc_id}
    edges = []
    for level in range(max(1, min(depth, 4))):
        nxt = set()
        for dId in frontier:
            for r in con.execute("SELECT * FROM relations WHERE from_doc=? OR to_doc=?", (dId, dId)):
                if r["rel_id"] in seen_rel:
                    continue
                if types and r["rel_type"] not in types:
                    continue
                if path and level == 0 and not ((r["from_doc"] == doc_id and r["from_path"] in ("", path)) or (r["to_doc"] == doc_id and r["to_path"] in ("", path))):
                    continue
                seen_rel.add(r["rel_id"])
                edges.append({"rel_id": r["rel_id"], "from": r["from_doc"] + (f":{r['from_path']}" if r["from_path"] else ""),
                              "type": r["rel_type"], "to": r["to_doc"] + (f":{r['to_path']}" if r["to_path"] else ""),
                              "basis": r["basis"], "status": r["status"],
                              "label": ("INFERRED – analyst judgement, not stated in sources" if r["basis"] == "inferred" else "EXPLICIT – stated by a source"),
                              "effective_date": r["effective_date"], "evidence": r["evidence"], "evidence_ref": r["evidence_ref"],
                              "note": r["note"], "resolution": ({"by": r["resolved_by"], "at": r["resolved_at"], "note": r["resolution_note"]} if r["resolved_by"] else None),
                              "depth": level + 1})
                nxt.add(r["to_doc"] if r["from_doc"] == dId else r["from_doc"])
        frontier = nxt - {doc_id}
        if not frontier:
            break
    amend = [dict(r) for r in con.execute("SELECT amending_ref, title, scope, in_force, travaux FROM amendments WHERE doc_id=? ORDER BY amend_id", (doc_id,))]
    sched = [dict(r) for r in con.execute("SELECT provisions, applies_from, description, valid_from, valid_to, source_stable_id FROM schedule WHERE doc_id=? ORDER BY valid_from, applies_from", (doc_id,))]
    out = {"doc_id": doc_id, "path": path, "relations": edges,
           "rule": "Only EXPLICIT supersedes/repeals/replaces-from-date relations end a document's validity. Publication order does not."}
    if amend:
        out["amendment_register"] = amend[-25:]
        out["amendment_register_note"] = f"{len(amend)} amendments recorded; last 25 shown (source: Regeringskansliet SFSR)."
    if sched:
        out["application_schedule"] = sched
    return out


# ---------------------------------------------------------------- provenance

def provenance(con, doc_id: str | None = None, version_id: str | None = None) -> dict:
    if version_id and not doc_id:
        r = con.execute("SELECT doc_id FROM versions WHERE version_id=?", (version_id,)).fetchone()
        if not r:
            raise ValueError("unknown version_id")
        doc_id = r["doc_id"]
    d = con.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
    if not d:
        raise ValueError(f"unknown doc_id {doc_id}")
    vs = con.execute("SELECT version_id, language, version_label, source_url, retrieved_at, published_date, adopted_date, effective_from, effective_to, "
                     "amended_through, date_basis, raw_sha256, raw_path, raw_media_type, text_sha256, char_count, previous_version_id, review_status, "
                     "reviewed_by, reviewed_at, review_note FROM versions WHERE doc_id=? " + ("AND version_id=? " if version_id else "") + "ORDER BY language, created_at",
                     (doc_id, version_id) if version_id else (doc_id,)).fetchall()
    fl = con.execute("SELECT at, language, url, http_status, outcome, detail FROM fetch_log WHERE doc_id=? ORDER BY fetch_id DESC LIMIT 10", (doc_id,)).fetchall()
    cl = con.execute("SELECT at, actor, action, target, detail FROM change_log WHERE target=? OR target LIKE ? ORDER BY log_id DESC LIMIT 15", (doc_id, doc_id + "@%")).fetchall()
    return {"document": {**_doc_brief(d), "verification_note": d["verification_note"], "reuse_basis": d["reuse_basis"],
                         "identifiers": _j(d["identifiers"]), "created_at": d["created_at"], "updated_at": d["updated_at"]},
            "versions": [{**dict(v), "date_basis": _j(v["date_basis"])} for v in vs],
            "fetch_log": [dict(r) for r in fl], "change_log": [dict(r) for r in cl],
            "integrity": "Version text and raw source are content-addressed (SHA-256); stored versions cannot be modified or deleted."}


# ---------------------------------------------------------------- coverage

def coverage(con, topic: str | None = None, include_collected: bool = False) -> dict:
    t = (topic or "").lower().strip()

    def match(*fields):
        return not t or any(t in (f or "").lower() for f in fields)
    gaps = [dict(r) for r in con.execute("SELECT * FROM coverage WHERE status!='collected' ORDER BY category, item_id") if match(r["title"], r["topics"], r["reason"], r["category"])]
    qs = [{**dict(r), "related": _j(r["related"])} for r in con.execute("SELECT * FROM open_questions ORDER BY q_id") if match(r["question"], r["topic"], r["topics"], r["why_open"])]
    sup = [dict(r) for r in con.execute("SELECT * FROM support_functions")]
    counts = {r["status"]: r["n"] for r in con.execute("SELECT status, count(*) AS n FROM coverage GROUP BY status")}
    unresolved = [dict(rel_id=r["rel_id"], frm=r["from_doc"], type=r["rel_type"], to=r["to_doc"], evidence=r["evidence"])
                  for r in con.execute("SELECT * FROM relations WHERE status='uncertain'") if match(r["evidence"], r["from_doc"], r["to_doc"])]
    out = {"topic": topic, "coverage_counts": counts, "gaps": gaps, "open_questions": qs,
           "uncertain_relations": unresolved, "support_functions": sup,
           "corpus_built": dict(con.execute("SELECT key, value FROM meta").fetchall())}
    if include_collected:
        out["collected"] = [dict(item_id=r["item_id"], category=r["category"], title=r["title"]) for r in con.execute("SELECT * FROM coverage WHERE status='collected' ORDER BY category")]
    return out


def list_sources(con, issuer_level: str | None = None, legal_status: str | None = None, topic: str | None = None) -> dict:
    rows = con.execute("SELECT d.*, (SELECT group_concat(DISTINCT language) FROM versions v WHERE v.doc_id=d.doc_id) AS langs, "
                       "(SELECT count(*) FROM versions v WHERE v.doc_id=d.doc_id) AS nver FROM documents d ORDER BY authority_rank, doc_id").fetchall()
    out = []
    for d in rows:
        if issuer_level and d["issuer_level"] != issuer_level:
            continue
        if legal_status and d["legal_status"] != legal_status:
            continue
        if topic and topic.lower() not in (d["topics"] or "").lower() and topic.lower() not in d["title"].lower():
            continue
        out.append({**_doc_brief(d), "languages": d["langs"], "versions": d["nver"]})
    return {"count": len(out), "documents": out}
