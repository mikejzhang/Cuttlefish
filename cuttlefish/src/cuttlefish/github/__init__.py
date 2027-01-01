"""GitHub: the API's side of the target app's repository (ADR-0010, ARCHITECTURE.md 6).

Only the API uses this package; the worker never talks to GitHub. The API signs in as
the GitHub App installed on the target app's repository (`app`), keeps a bare mirror of
the repository that the worker reads (`mirror`), and runs git with the App's token
without writing it anywhere (`git`).
"""
