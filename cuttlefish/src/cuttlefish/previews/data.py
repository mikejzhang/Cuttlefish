"""Where a preview's data comes from (spec 7.6).

The source is swappable, so later sources (data made for one bug, anonymised snapshots)
can be added without changing how previews run. v1 has only the seed data: the same
realistic data as the test build, so the requester can repeat their steps.
"""

from typing import Protocol

from cuttlefish.target_app import TargetAppConfig


class PreviewDataSource(Protocol):
    """Fills a preview's database before the app starts."""

    @property
    def name(self) -> str: ...

    def command(self, config: TargetAppConfig) -> str:
        """The shell command that prepares the data, run in the app's folder after the
        build and before the app starts. It has no network access."""
        ...


class SeedData:
    """The target app's seed data, through its `seed` command (contract section 1)."""

    name = "seed"

    def command(self, config: TargetAppConfig) -> str:
        return config.commands.seed
