"""Change size against the true fix, and the control's guard on what it may write."""

import os
from pathlib import Path

from cuttlefish.evaluation.control import _allowed_path  # pyright: ignore[reportPrivateUsage]
from cuttlefish.evaluation.database import eval_database_url
from cuttlefish.evaluation.scoring import change_size
from cuttlefish.target_app import load_target_app_config
from tests.evaluation.toy import git, make_toy_app


async def test_change_size_counts_files_and_lines_without_the_acceptance_tests(
    tmp_path: Path,
) -> None:
    repo, base = make_toy_app(tmp_path / "app")
    (repo / "src" / "status.ts").write_text('export const status = "fine";\nexport const x = 1;\n')
    (repo / "e2e" / "cuttlefish").mkdir(parents=True)
    (repo / "e2e" / "cuttlefish" / "status.spec.ts").write_text("a\nb\nc\n")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "Change")
    final = git(repo, "rev-parse", "HEAD")

    assert await change_size(repo, base, final, exclude="e2e/cuttlefish/") == (1, 3)
    assert await change_size(repo, base, final) == (2, 6)


def test_the_control_may_write_only_editable_paths_inside_the_repository(tmp_path: Path) -> None:
    repo, _ = make_toy_app(tmp_path / "app")
    rules = load_target_app_config(repo).rules
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, repo / "src" / "escape")

    assert _allowed_path(repo, rules, "src/status.ts") == "src/status.ts"
    assert _allowed_path(repo, rules, "./src//status.ts") == "src/status.ts"
    assert _allowed_path(repo, rules, "src/new/file.ts") == "src/new/file.ts"
    assert _allowed_path(repo, rules, "package.json") is None  # protected
    assert _allowed_path(repo, rules, "src/status.test.ts") is None  # an existing test's pattern
    assert _allowed_path(repo, rules, "../outside/x.ts") is None
    assert _allowed_path(repo, rules, "/etc/passwd") is None
    assert _allowed_path(repo, rules, "src/escape/x.ts") is None  # through a symlink


def test_the_eval_database_sits_next_to_the_configured_one() -> None:
    url = "postgresql+psycopg://user:p%40ss@localhost:5432/cuttlefish_harness"

    assert eval_database_url(url) == (
        "postgresql+psycopg://user:p%40ss@localhost:5432/cuttlefish_harness_eval"
    )
