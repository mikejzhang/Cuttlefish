"""Redacting personal data from report text before it is stored (spec 9, ADR-0012).

    redactor = Redactor()                 # loads spaCy's model: do it once, at start-up
    redactor.redact("Ada (ada@example.com) can't save")  # "<PERSON> (<EMAIL_ADDRESS>) can't save"

Each finding is replaced by its type in angle brackets, so the text still reads
sensibly for triage and the agent. Redaction is best effort: names in unusual forms
can slip through (ADR-0012). Presidio is synchronous; call it from a thread in async
code.
"""

import logging
import re

from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_anonymizer import AnonymizerEngine

# What counts as personal data in a bug report. Presidio's URL and DATE_TIME types are
# left out on purpose: *Page or URL* and phrases like "since Tuesday" are what makes a
# report reproducible, and replacing them would make it useless. Personal data inside
# a URL, such as an email in its query, is still caught as EMAIL_ADDRESS.
ENTITIES = (
    "PERSON",
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "CREDIT_CARD",
    "IBAN_CODE",
    "IP_ADDRESS",
    "US_SSN",
    "LOCATION",
)

SPACY_MODEL = "en_core_web_sm"

# Presidio's own email pattern allows `/`, `?` and `=` before the `@`, so in
# `https://app.example.org/tasks?user=ada@example.com` it takes the whole URL as the
# address. This one allows only the usual address characters, so the page survives
# and only the address is replaced.
EMAIL = PatternRecognizer(
    supported_entity="EMAIL_ADDRESS",
    name="StrictEmailRecognizer",
    patterns=[
        Pattern(
            "email", r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b", 0.9
        )
    ],
)

# The scheme and host of a URL, such as `http://127.0.0.1:8766`. That host is a
# server's address, not a person's, so an IP address there is left alone.
URL_HOST = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/?#]+", re.IGNORECASE)


class Redactor:
    def __init__(self) -> None:
        # Presidio logs a line for each recognizer it skips for other languages.
        logging.getLogger("presidio-analyzer").setLevel(logging.ERROR)
        provider = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en", "model_name": SPACY_MODEL}],
            }
        )
        self._analyzer = AnalyzerEngine(
            nlp_engine=provider.create_engine(), supported_languages=["en"]
        )
        self._analyzer.registry.remove_recognizer("EmailRecognizer")
        self._analyzer.registry.add_recognizer(EMAIL)
        self._anonymizer = AnonymizerEngine()

    def redact(self, text: str) -> str:
        findings = self._analyzer.analyze(text=text, language="en", entities=list(ENTITIES))
        hosts = [match.span() for match in URL_HOST.finditer(text)]
        findings = [
            finding
            for finding in findings
            if not (
                finding.entity_type == "IP_ADDRESS"
                and any(start <= finding.start and finding.end <= end for start, end in hosts)
            )
        ]
        if not findings:
            return text
        return self._anonymizer.anonymize(text=text, analyzer_results=findings).text  # pyright: ignore[reportArgumentType]

    def redact_all(self, values: dict[str, str]) -> dict[str, str]:
        return {name: self.redact(value) for name, value in values.items()}
