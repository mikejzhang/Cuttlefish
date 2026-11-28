from pathlib import Path

import pytest
import yaml

from cuttlefish.target_app import (
    InvalidPath,
    TargetAppConfig,
    TargetAppConfigError,
    load_target_app_config,
    normalise_path,
    parse_target_app_config,
)
from tests.sandbox.conftest import STANDIN_CONFIG, run_git, standin_path, standin_pin


def standin_config() -> TargetAppConfig:
    return parse_target_app_config(STANDIN_CONFIG.read_text())


def config_with(**changes: object) -> str:
    data = yaml.safe_load(STANDIN_CONFIG.read_text())
    data.update(changes)
    return yaml.safe_dump(data)


def test_the_standin_config_loads(tmp_path: Path) -> None:
    (tmp_path / ".cuttlefish.yml").write_text(STANDIN_CONFIG.read_text())
    config = load_target_app_config(tmp_path)
    assert config.runtime.node == "22"
    assert config.runtime.package_manager == "pnpm"
    assert config.commands.test_file == "pnpm exec playwright test {path}"
    assert config.acceptance_tests_dir == "e2e/cuttlefish"
    assert "src/db/schema.ts" in config.protected


def test_the_pinned_standin_config_loads() -> None:
    repo, pin = standin_path(), standin_pin()
    if not (repo / ".git").exists():
        pytest.skip(f"no stand-in clone at {repo}")
    try:
        text = run_git(repo, "show", f"{pin.commit}:.cuttlefish.yml")
    except Exception:
        pytest.skip(f"pinned commit {pin.commit[:12]} not in {repo}")
    assert parse_target_app_config(text).editable == ("src/**",)


@pytest.mark.parametrize("contract", [1, 2])
def test_contracts_1_and_2_are_accepted(contract: int) -> None:
    assert parse_target_app_config(config_with(contract=contract)).contract == contract


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"contract": 3}, "contract 3"),
        ({"surprise": True}, "surprise"),
        ({"editable": []}, "editable"),
        ({"acceptance_tests_dir": "../elsewhere"}, ".."),
        ({"acceptance_tests_dir": "/abs"}, "relative"),
    ],
)
def test_invalid_configs_are_refused(changes: dict[str, object], message: str) -> None:
    with pytest.raises(TargetAppConfigError, match=message):
        parse_target_app_config(config_with(**changes))


def test_test_file_needs_a_path_placeholder() -> None:
    commands = standin_config().commands.model_dump() | {"test_file": "pnpm test:e2e"}
    with pytest.raises(TargetAppConfigError, match=r"\{path\}"):
        parse_target_app_config(config_with(commands=commands))


def test_a_missing_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(TargetAppConfigError, match="not found"):
        load_target_app_config(tmp_path)


@pytest.mark.parametrize(
    "path",
    [
        "src/lib/dates.ts",
        "src/app/events/[id]/page.tsx",
        "src/lib/new-folder/new-file.ts",
        "./src//lib/dates.ts",
    ],
)
def test_application_source_is_editable(path: str) -> None:
    assert standin_config().rules.is_editable(path)


@pytest.mark.parametrize(
    "path",
    [
        # protected wins over editable (src/**)
        "src/db/schema.ts",
        "src/db/seed.ts",
        "src/lib/dates.test.ts",
        "src/components/Card.test.tsx",
        # outside editable
        "e2e/events.spec.ts",
        "e2e/cuttlefish/report.spec.ts",
        "package.json",
        "pnpm-lock.yaml",
        "vitest.config.mts",
        "next.config.ts",
        "tsconfig.json",
        ".env",
        ".env.local",
        ".github/workflows/ci.yml",
        "drizzle/0000_init.sql",
        "README.md",
        # always protected, whatever the file says
        ".cuttlefish.yml",
        ".git/config",
    ],
)
def test_other_paths_are_not_editable(path: str) -> None:
    assert not standin_config().rules.is_editable(path)


@pytest.mark.parametrize(
    ("path", "protected"),
    [
        ("vitest.setup.test.ts", True),  # **/*.test.ts matches at the root ...
        ("src/a/b/c.test.ts", True),  # ... and nested
        ("drizzle.config.ts", True),  # *.config.* matches at the root ...
        ("src/lib/app.config.ts", False),  # ... only
        ("src/lib/dates.ts", False),
    ],
)
def test_glob_rules(path: str, protected: bool) -> None:
    assert standin_config().rules.is_protected(path) is protected


def test_only_the_acceptance_tests_dir_is_writable_in_specify() -> None:
    rules = standin_config().rules
    assert rules.in_acceptance_tests_dir("e2e/cuttlefish/report-42.spec.ts")
    assert rules.in_acceptance_tests_dir("e2e/cuttlefish/nested/x.spec.ts")
    assert not rules.in_acceptance_tests_dir("e2e/cuttlefish")
    assert not rules.in_acceptance_tests_dir("e2e/events.spec.ts")
    assert not rules.in_acceptance_tests_dir("src/lib/dates.ts")


def test_the_acceptance_tests_dir_is_protected_outside_specify_even_if_unlisted() -> None:
    config = parse_target_app_config(
        config_with(acceptance_tests_dir="acceptance/", protected=[], editable=["**"])
    )
    rules = config.rules
    assert rules.acceptance_tests_dir == "acceptance"
    assert not rules.is_editable("acceptance/report.spec.ts")
    assert rules.is_editable("anything/else.ts")
    assert rules.is_protected("acceptance/report.spec.ts", include_acceptance_tests=True)
    assert not rules.is_protected("acceptance/report.spec.ts")


@pytest.mark.parametrize("path", ["", ".", "/etc/passwd", "../x", "src/../../x", "a\\b", "a\0b"])
def test_invalid_paths_are_refused(path: str) -> None:
    with pytest.raises(InvalidPath):
        normalise_path(path)
