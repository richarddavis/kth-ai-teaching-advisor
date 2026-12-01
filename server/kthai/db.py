"""Corpus database schema and connection helpers.

The schema keeps every retrieved text as an immutable version. Triggers refuse
updates to a version's text, hashes or provenance and refuse deletion of
versions, provisions and change-log entries, so history cannot be overwritten
through any client, including the admin tools.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

SCHEMA_VERSION = "1"

LEGAL_STATUS = {
    # value: (tier, description)
    "binding-law": (1, "Legally binding legislation (EU regulation or directive, Swedish act or ordinance)"),
    "binding-institutional": (2, "Binding within KTH: formal decision, regulation (föreskrift), rules of procedure or guideline (riktlinje) adopted under delegated authority"),
    "institutional-guidance": (3, "KTH guidance or recommendations without formal decision status"),
    "nonbinding-guidance": (4, "Guidance from a public authority or sector body; persuasive but not binding on KTH teachers"),
    "draft": (5, "Draft or consultation material; not adopted"),
    "informational": (6, "News, announcements or reports; evidence of facts, not norms"),
}

SCHEMA = r"""
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
  doc_id              TEXT PRIMARY KEY,
  title               TEXT NOT NULL,
  title_alt           TEXT,
  issuer              TEXT NOT NULL,
  issuer_level        TEXT NOT NULL CHECK (issuer_level IN ('eu','se-state','se-agency','sector','kth-central','kth-unit')),
  doc_type            TEXT NOT NULL,
  legal_status        TEXT NOT NULL CHECK (legal_status IN ('binding-law','binding-institutional','institutional-guidance','nonbinding-guidance','draft','informational')),
  authority_rank      INTEGER NOT NULL,
  jurisdiction        TEXT,
  registration_number TEXT,
  identifiers         TEXT,           -- JSON object (celex, sfs, eli, kth diarienummer ...)
  scope               TEXT,
  applicability       TEXT,
  legal_basis         TEXT,
  topics              TEXT,           -- JSON array
  access              TEXT NOT NULL CHECK (access IN ('public','kth-intranet-public','kth-login','restricted','not-located')),
  reuse_basis         TEXT,
  verification_status TEXT NOT NULL CHECK (verification_status IN ('verified-primary','verified-secondary','partially-verified','unverified','disputed')),
  verification_note   TEXT,
  notes               TEXT,
  created_at          TEXT NOT NULL,
  updated_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS versions (
  version_id          TEXT PRIMARY KEY,
  doc_id              TEXT NOT NULL REFERENCES documents(doc_id),
  language            TEXT NOT NULL,
  version_label       TEXT NOT NULL,
  source_url          TEXT NOT NULL,
  retrieved_at        TEXT NOT NULL,
  published_date      TEXT,
  adopted_date        TEXT,
  effective_from      TEXT,
  effective_to        TEXT,
  amended_through     TEXT,
  expiry_date         TEXT,
  date_basis          TEXT,           -- JSON: how each date was established
  raw_sha256          TEXT,
  raw_path            TEXT,
  raw_media_type      TEXT,
  text_sha256         TEXT NOT NULL,
  text                TEXT NOT NULL,
  char_count          INTEGER NOT NULL,
  previous_version_id TEXT REFERENCES versions(version_id),
  review_status       TEXT NOT NULL DEFAULT 'approved' CHECK (review_status IN ('pending','approved','rejected')),
  reviewed_by         TEXT,
  reviewed_at         TEXT,
  review_note         TEXT,
  created_at          TEXT NOT NULL,
  UNIQUE (doc_id, language, text_sha256)
);
CREATE INDEX IF NOT EXISTS versions_doc ON versions(doc_id, language);

CREATE TABLE IF NOT EXISTS provisions (
  prov_uid   TEXT PRIMARY KEY,        -- <version_id>#<path>
  stable_id  TEXT NOT NULL,           -- <doc_id>:<path>; same provision across versions and languages
  version_id TEXT NOT NULL REFERENCES versions(version_id),
  doc_id     TEXT NOT NULL REFERENCES documents(doc_id),
  language   TEXT NOT NULL,
  path       TEXT NOT NULL,
  label      TEXT NOT NULL,
  heading    TEXT,
  kind       TEXT NOT NULL,
  ordinal    INTEGER NOT NULL,
  text       TEXT NOT NULL,
  sha256     TEXT NOT NULL,
  valid_from TEXT,                    -- provision-level wording dates (e.g. Riksdagen /Träder i kraft I:/ markers)
  valid_to   TEXT
);
CREATE INDEX IF NOT EXISTS provisions_stable ON provisions(stable_id);
CREATE INDEX IF NOT EXISTS provisions_version ON provisions(version_id, ordinal);

CREATE VIRTUAL TABLE IF NOT EXISTS provisions_fts USING fts5(
  heading, label, text,
  content='provisions', content_rowid='rowid',
  tokenize = "unicode61 remove_diacritics 0 tokenchars '-'"
);

CREATE TRIGGER IF NOT EXISTS provisions_ai AFTER INSERT ON provisions BEGIN
  INSERT INTO provisions_fts(rowid, heading, label, text) VALUES (new.rowid, new.heading, new.label, new.text);
END;

CREATE TABLE IF NOT EXISTS relations (
  rel_id          INTEGER PRIMARY KEY,
  from_doc        TEXT NOT NULL REFERENCES documents(doc_id),
  from_path       TEXT NOT NULL DEFAULT '',
  to_doc          TEXT NOT NULL REFERENCES documents(doc_id),
  to_path         TEXT NOT NULL DEFAULT '',
  rel_type        TEXT NOT NULL CHECK (rel_type IN ('amends','supersedes','repeals','consolidates','implements','supplements','legal-basis','delegated-under','references','guidance-on','translation-of','conflicts-with','tension-with','replaces-from-date')),
  basis           TEXT NOT NULL CHECK (basis IN ('explicit','inferred')),
  status          TEXT NOT NULL CHECK (status IN ('verified','uncertain','rejected')),
  effective_date  TEXT,
  evidence        TEXT NOT NULL,
  evidence_ref    TEXT,
  note            TEXT,
  created_by      TEXT NOT NULL,
  created_at      TEXT NOT NULL,
  resolved_by     TEXT,
  resolved_at     TEXT,
  resolution_note TEXT,
  UNIQUE (from_doc, from_path, to_doc, to_path, rel_type)
);

CREATE TABLE IF NOT EXISTS amendments (
  amend_id     INTEGER PRIMARY KEY,
  doc_id       TEXT NOT NULL REFERENCES documents(doc_id),
  amending_ref TEXT NOT NULL,          -- e.g. SFS 2025:557, Regulation (EU) 2026/1744
  title        TEXT,
  scope        TEXT,                   -- provisions changed, as stated by the register
  in_force     TEXT,
  travaux      TEXT,                   -- förarbeten
  source       TEXT NOT NULL,          -- where this row was read
  retrieved_at TEXT NOT NULL,
  UNIQUE (doc_id, amending_ref)
);

CREATE TABLE IF NOT EXISTS schedule (
  sched_id     INTEGER PRIMARY KEY,
  doc_id       TEXT NOT NULL REFERENCES documents(doc_id),
  provisions   TEXT NOT NULL,
  applies_from TEXT NOT NULL,
  applies_to   TEXT,
  description  TEXT NOT NULL,
  source_stable_id TEXT,
  valid_from   TEXT,                 -- when this schedule entry became law
  valid_to     TEXT,                 -- when it was replaced by an amendment
  note         TEXT
);

CREATE TABLE IF NOT EXISTS coverage (
  item_id     TEXT PRIMARY KEY,
  category    TEXT NOT NULL,
  title       TEXT NOT NULL,
  status      TEXT NOT NULL CHECK (status IN ('collected','partial','missing','restricted','not-located','out-of-scope')),
  doc_id      TEXT,
  url         TEXT,
  reason      TEXT,
  next_step   TEXT,
  topics      TEXT
);

CREATE TABLE IF NOT EXISTS open_questions (
  q_id        TEXT PRIMARY KEY,
  topic       TEXT NOT NULL,
  question    TEXT NOT NULL,
  why_open    TEXT NOT NULL,
  related     TEXT,                  -- JSON list of doc_id or stable_id
  who_to_ask  TEXT,
  status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','answered','withdrawn')),
  answer      TEXT,
  topics      TEXT
);

CREATE TABLE IF NOT EXISTS support_functions (
  func_id  TEXT PRIMARY KEY,
  name     TEXT NOT NULL,
  handles  TEXT NOT NULL,
  contact  TEXT,
  source   TEXT
);

CREATE TABLE IF NOT EXISTS change_log (
  log_id  INTEGER PRIMARY KEY,
  at      TEXT NOT NULL,
  actor   TEXT NOT NULL,
  action  TEXT NOT NULL,
  target  TEXT NOT NULL,
  detail  TEXT
);

CREATE TABLE IF NOT EXISTS fetch_log (
  fetch_id    INTEGER PRIMARY KEY,
  at          TEXT NOT NULL,
  doc_id      TEXT NOT NULL,
  language    TEXT NOT NULL,
  url         TEXT NOT NULL,
  http_status INTEGER,
  raw_sha256  TEXT,
  outcome     TEXT NOT NULL,          -- new-version | unchanged | error | pending-review
  detail      TEXT
);

CREATE TRIGGER IF NOT EXISTS versions_immutable BEFORE UPDATE OF
  version_id, doc_id, language, source_url, retrieved_at, raw_sha256, raw_path, text_sha256, text, char_count, created_at
ON versions BEGIN
  SELECT RAISE(ABORT, 'versions are immutable: add a new version instead');
END;
CREATE TRIGGER IF NOT EXISTS versions_no_delete BEFORE DELETE ON versions BEGIN
  SELECT RAISE(ABORT, 'versions cannot be deleted');
END;
CREATE TRIGGER IF NOT EXISTS provisions_immutable BEFORE UPDATE ON provisions BEGIN
  SELECT RAISE(ABORT, 'provisions are immutable');
END;
CREATE TRIGGER IF NOT EXISTS provisions_no_delete BEFORE DELETE ON provisions BEGIN
  SELECT RAISE(ABORT, 'provisions cannot be deleted');
END;
CREATE TRIGGER IF NOT EXISTS change_log_immutable BEFORE UPDATE ON change_log BEGIN
  SELECT RAISE(ABORT, 'change log is append-only');
END;
CREATE TRIGGER IF NOT EXISTS change_log_no_delete BEFORE DELETE ON change_log BEGIN
  SELECT RAISE(ABORT, 'change log is append-only');
END;
CREATE TRIGGER IF NOT EXISTS relations_no_delete BEFORE DELETE ON relations BEGIN
  SELECT RAISE(ABORT, 'relations are never deleted; set status to rejected');
END;
"""


def default_db_path() -> Path:
    env = os.environ.get("KTHAI_DB")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "data" / "corpus.sqlite"


def connect_readonly(path: Path | str | None = None) -> sqlite3.Connection:
    """Open the corpus read-only. Any write through this connection fails."""
    p = Path(path) if path else default_db_path()
    if not p.exists():
        raise FileNotFoundError(f"corpus database not found at {p}")
    # A shipped snapshot has no WAL and never changes, so it can be opened as
    # immutable (works on read-only media). A live admin database may have a WAL.
    wal = Path(str(p) + "-wal")
    flags = "mode=ro" if wal.exists() else "mode=ro&immutable=1"
    con = sqlite3.connect(f"file:{p}?{flags}", uri=True, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only = ON")
    return con


def connect_writable(path: Path | str) -> sqlite3.Connection:
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    return con


def init_schema(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)
    con.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
    con.commit()
