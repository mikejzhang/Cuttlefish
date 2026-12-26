"""The evaluation's hidden material in `eval/` (ARCHITECTURE.md 11, spec 10).

    eval/
        target-app.lock          the target app's repository and pinned commit
        bugs/<id>/
            bug.yml              title, feature, tiers and the true fix's size
            plant.patch          turns the pinned commit into the buggy version
            report.yml           the requester's report: symptoms only
            referee/*.spec.ts    hidden referee tests
        regression/*.spec.ts     hidden regression tests
        triage/*.yml             labelled triage requests

Hidden tests never enter a sandbox the agent works in. For scoring they are copied
into a fresh tree at `REFEREE_DIR` and `REGRESSION_DIR`, next to the app's own
end-to-end tests, whose fixtures they import.

    material = load_material()          # from eval/ in this checkout
    for bug in material.bugs: ...
"""

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from cuttlefish.request_types import (
    InvalidSubmission,
    RequestType,
    load_request_types,
    validate_submission,
)

EVAL_DIR = Path(__file__).resolve().parents[4] / "eval"
LOCK_FILE = "target-app.lock"
REPORT_TYPE = "bug"

# Where hidden tests go in a scoring tree, relative to the target app's root.
REFEREE_DIR = "e2e/referee"
REGRESSION_DIR = "e2e/regression"
HIDDEN_TEST_SUFFIX = ".spec.ts"

_COMMIT_ID = re.compile(r"^[0-9a-f]{40}$")
_BUG_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

type TriageOutcome = Literal["actionable", "duplicate", "needs_more_info", "out_of_scope"]


class MaterialError(Exception):
    """A file in `eval/` is missing or invalid. The message names the file."""

    def __init__(self, path: Path, problem: str) -> None:
        self.path = path
        super().__init__(f"{path}: {problem}")


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class TargetAppLock(_Strict):
    repository: str
    commit: str

    @field_validator("commit")
    @classmethod
    def _full_commit_id(cls, value: str) -> str:
        if not _COMMIT_ID.match(value):
            raise ValueError("must be a full 40-character commit id")
        return value


class FixSize(_Strict):
    """The size of the true fix: files and lines changed (spec 10, change size)."""

    files: int = Field(ge=1)
    lines: int = Field(ge=1)


class BugSpec(_Strict):
    title: str = Field(min_length=1)
    feature: str = Field(min_length=1)
    tiers: tuple[str, ...]
    true_fix: FixSize


@dataclass(frozen=True)
class HiddenTest:
    """A hidden test file and where it goes in a scoring tree."""

    source: Path
    dest: str  # relative to the target app's root


@dataclass(frozen=True)
class Bug:
    id: str
    folder: Path
    spec: BugSpec
    report: Mapping[str, str]  # checked with validate_submission() (interface B)
    patch: Path
    referee: tuple[HiddenTest, ...]


class _TriageFile(_Strict):
    expected: TriageOutcome
    report: dict[str, Any]
    original: dict[str, Any] | None = None


@dataclass(frozen=True)
class TriageRequest:
    id: str
    path: Path
    expected: TriageOutcome
    report: Mapping[str, str]
    # For a duplicate: the open ticket it duplicates, created before it is triaged.
    original: Mapping[str, str] | None


@dataclass(frozen=True)
class Material:
    root: Path
    lock: TargetAppLock
    bugs: tuple[Bug, ...]
    regression: tuple[HiddenTest, ...]
    triage: tuple[TriageRequest, ...]

    def bug(self, bug_id: str) -> Bug:
        for bug in self.bugs:
            if bug.id == bug_id:
                return bug
        raise KeyError(f"no planted bug {bug_id!r}; known: {', '.join(self.bug_ids)}")

    @property
    def bug_ids(self) -> tuple[str, ...]:
        return tuple(bug.id for bug in self.bugs)


def load_material(root: Path = EVAL_DIR) -> Material:
    """Load and check everything in `eval/`. Raises `MaterialError` naming the file."""
    report_type = load_request_types()[REPORT_TYPE]
    return Material(
        root=root,
        lock=load_lock(root / LOCK_FILE),
        bugs=tuple(load_bug(folder, report_type) for folder in _subfolders(root / "bugs")),
        regression=tuple(
            HiddenTest(path, f"{REGRESSION_DIR}/{path.name}")
            for path in _hidden_tests(root / "regression")
        ),
        triage=tuple(
            load_triage_request(path, report_type) for path in _yaml_files(root / "triage")
        ),
    )


def load_lock(path: Path) -> TargetAppLock:
    try:
        return TargetAppLock.model_validate(tomllib.loads(_read(path)))
    except (tomllib.TOMLDecodeError, ValidationError) as error:
        raise MaterialError(path, str(error)) from error


def load_bug(folder: Path, report_type: RequestType) -> Bug:
    """One bug folder: `bug.yml`, `plant.patch`, `report.yml` and `referee/`."""
    if not _BUG_ID.match(folder.name):
        raise MaterialError(folder, "a bug's folder name must be lowercase words and hyphens")
    spec_path = folder / "bug.yml"
    try:
        spec = BugSpec.model_validate(_yaml_mapping(spec_path))
    except ValidationError as error:
        raise MaterialError(spec_path, str(error)) from error
    patch = folder / "plant.patch"
    if not _read(patch).strip():
        raise MaterialError(patch, "empty")
    report_path = folder / "report.yml"
    return Bug(
        id=folder.name,
        folder=folder,
        spec=spec,
        report=_report(report_path, _yaml_mapping(report_path), report_type),
        patch=patch,
        referee=tuple(
            HiddenTest(path, f"{REFEREE_DIR}/{path.name}")
            for path in _hidden_tests(folder / "referee")
        ),
    )


def load_triage_request(path: Path, report_type: RequestType) -> TriageRequest:
    try:
        data = _TriageFile.model_validate(_yaml_mapping(path))
    except ValidationError as error:
        raise MaterialError(path, str(error)) from error
    if (data.expected == "duplicate") != (data.original is not None):
        raise MaterialError(path, "a duplicate needs an `original`, and only a duplicate has one")
    return TriageRequest(
        id=path.stem,
        path=path,
        expected=data.expected,
        report=_report(path, data.report, report_type),
        original=_report(path, data.original, report_type) if data.original else None,
    )


def _report(path: Path, data: Mapping[str, Any], report_type: RequestType) -> dict[str, str]:
    try:
        return validate_submission(report_type, data)
    except InvalidSubmission as invalid:
        problems = "; ".join(f"{error.field}: {error.message}" for error in invalid.errors)
        raise MaterialError(path, f"not a valid {report_type.name} report: {problems}") from None


def _hidden_tests(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise MaterialError(folder, "missing")
    tests = sorted(folder.glob(f"*{HIDDEN_TEST_SUFFIX}"))
    if not tests:
        raise MaterialError(folder, f"no hidden tests (*{HIDDEN_TEST_SUFFIX})")
    return tests


def _subfolders(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise MaterialError(folder, "missing")
    return sorted(path for path in folder.iterdir() if path.is_dir())


def _yaml_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise MaterialError(folder, "missing")
    return sorted(folder.glob("*.yml"))


def _yaml_mapping(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(_read(path))
    except yaml.YAMLError as error:
        raise MaterialError(path, f"not valid YAML: {error}") from error
    if not isinstance(data, dict):
        raise MaterialError(path, "must be a YAML mapping")
    return data  # pyright: ignore[reportUnknownVariableType]


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise MaterialError(path, "missing") from None
