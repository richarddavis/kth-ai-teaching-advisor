# KTH AI Teaching Advisor

**Unofficial prototype pending KTH institutional validation.** Not a KTH service, not legal advice and not a KTH decision.

A Claude Code plugin for KTH teachers. Ask ordinary questions in Swedish or English about using AI in teaching, assessment and course administration, for example:

- "May I use Copilot to draft feedback on lab reports?"
- "Får jag kräva att studenterna skapar ett konto i en AI-tjänst?"
- "Can AI grade multiple-choice exams if I check the results?"
- "What did the AI Act require of us in March 2025?"

Answers separate legal requirements, KTH requirements and non-binding recommendations, cite the sources, and say when KTH guidance is missing or unclear and whom to ask.

## Install

At the prompt of a Claude Code terminal session:

```text
/plugin install kth-ai-teaching-advisor --marketplace richarddavis/kth-ai-teaching-advisor
```

Answer `y` to add the marketplace, then choose a scope.

From a shell:

```bash
claude plugin install kth-ai-teaching-advisor --marketplace richarddavis/kth-ai-teaching-advisor
```

In the Claude desktop app, where `/plugin` does not run: click + next to the prompt box, then Plugins, Add marketplace with `richarddavis/kth-ai-teaching-advisor`, then Add plugin.

Requirements: Claude Code and `python3` (3.10 or later) on the PATH.

## What it contains

- `skills/kth-ai-teaching-advisor/SKILL.md` – the advisory behaviour.
- `server/` – a read-only MCP server (Python standard library) with eight tools: `search_sources`, `get_document`, `get_provision`, `versions_at_date`, `trace_relations`, `get_provenance`, `coverage_gaps`, `list_sources`.
- `data/corpus.sqlite` – a read-only snapshot of the corpus, collected on 1 December 2026: EU law (AI Act original and consolidated texts, the 2026 Digital Omnibus, GDPR, the DSM copyright directive), Swedish statutes, guidance from IMY, Digg, UKÄ, SUHF, the European Commission and the EDPB, and KTH governing documents and guidance, including the rector's AI principles (HS-2026-2267). Every document is stored as full text with its versions, provisions, dates, provenance and SHA-256 hashes, plus explicit and inferred relations, known coverage gaps and open questions.
- `hooks/register.ts` – shows a reminder when a prompt appears to contain a Swedish personal identity number. Nothing is stored.

The corpus is a snapshot and is not updated automatically. It has known gaps, listed by the `coverage_gaps` tool: for example, the signed HS-2026-2267 decision, Digg's web guidelines, KTH's data processing agreements and case law.

## Validation

14 realistic teacher questions (feedback, grading, student data, mandatory accounts, exam integrity, copyright, approved tools, high-risk and prohibited AI, a historical date, conflicting and superseded guidance, pasted personal data) were each run in a fresh Claude Code session with only this plugin available. All answers were judged correct and grounded in the cited sources. In the pasted-personal-data case, the name and ID number appeared in no tool call or answer.
