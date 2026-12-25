"""The `quarantine` marker: a test known to be unreliable, kept out of pull requests.

    @pytest.mark.quarantine(issue=123)

Pull request CI deselects it (`-m "not quarantine"`); the nightly run still runs it, so it
isn't forgotten. Every quarantined test must name the issue tracking its fix, and
collection stops if one doesn't. Nothing is quarantined automatically.
"""

import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "quarantine(issue): unreliable, tracked by the issue; nightly runs only"
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        marker = item.get_closest_marker("quarantine")
        if marker is None:
            continue
        issue = marker.kwargs.get("issue")
        if marker.args or not isinstance(issue, int) or isinstance(issue, bool):
            raise pytest.UsageError(
                f"{item.nodeid}: quarantine needs the issue that tracks it, "
                "as @pytest.mark.quarantine(issue=<number>)"
            )
