"""The `quarantine` marker must name its issue (tests/quarantine.py)."""

import pytest

# The inner runs need only the plugin under test.
PLUGIN = (
    "-p",
    "tests.quarantine",
    "-p",
    "no:randomly",
    "-p",
    "no:asyncio",
    "-p",
    "no:cacheprovider",
)


def test_a_quarantined_test_names_its_issue_and_can_be_deselected(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.quarantine(issue=12)
        def test_unreliable(): pass

        def test_fine(): pass
        """
    )
    pytester.runpytest(*PLUGIN, "--strict-markers").assert_outcomes(passed=2)
    deselected = pytester.runpytest(*PLUGIN, "--strict-markers", "-m", "not quarantine")
    deselected.assert_outcomes(passed=1, deselected=1)


@pytest.mark.parametrize("arguments", ["", "12", "issue='#12'", "issue=True"])
def test_a_quarantine_without_an_issue_number_stops_collection(
    pytester: pytest.Pytester, arguments: str
) -> None:
    pytester.makepyfile(
        f"""
        import pytest

        @pytest.mark.quarantine({arguments})
        def test_unreliable(): pass
        """
    )
    result = pytester.runpytest(*PLUGIN)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*quarantine needs the issue that tracks it*"])
