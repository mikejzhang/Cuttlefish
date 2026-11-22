# ADR-0012: Microsoft Presidio for redacting personal data

- **Status:** Accepted
- **Date:** 2026-11-21

## Context

- In v1, report text and logs have personal data redacted **before storage** (spec section 9). Screenshots are stored as-is and only the owner sees them.
- Reports are written by people, often non-technical, so personal data arrives in free text: names, email addresses, phone numbers, sometimes addresses or card numbers.
- Redaction happens at intake, in the API, so it must be quick and work offline. It is not a security boundary like the sandbox; missing an occasional name is a privacy lapse, not a breach of the rules in section 9.
- ARCHITECTURE.md section 7 already named Presidio, but no record explained the choice.

## Decision

- **Microsoft Presidio** (`presidio-analyzer` and `presidio-anonymizer`) redacts report text before it is stored. Each finding is replaced by its type in angle brackets, for example `<EMAIL_ADDRESS>`, so the report still reads sensibly for triage and the agent.
- Presidio finds names with spaCy. We use the **small English model** (`en_core_web_sm`, about 12 MB), installed as a pinned dependency so it works offline and in CI.
- Redaction sits behind one function in the API, so the engine or its settings can change without touching intake.

## Alternatives considered

- **Regular expressions only.** Catches emails, phone and card numbers, but not names, which are the most common personal data in a bug report.
- **A model call to redact.** Accurate, but it costs money per report, sends raw personal data to the model provider before redaction, and adds a failure point to intake.
- **The large spaCy model** (`en_core_web_lg`, about 500 MB). Slightly better at names, at the cost of a much larger install, slower CI and slower start-up. Can be swapped in later if the small model misses too much.
- **No redaction in v1**, since reports are made against seed data (7.6). Requesters still type real names and contact details, and the spec requires redaction.

## Consequences

- spaCy and its model are the largest Python dependencies. They must support the project's Python version (3.14); if they don't yet, this needs revisiting before intake is built.
- Redaction is best effort: names in unusual forms can slip through. The planted injection and redaction checks (milestone 5) measure it.
- Redacted placeholders appear in what the agent reads, so prompts should explain them.
