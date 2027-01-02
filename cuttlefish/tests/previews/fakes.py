"""A fake preview backend for the loop tests: previews are entries in dictionaries, and the
test says when each is ready, fails or disappears."""

from dataclasses import dataclass, field

from cuttlefish.previews import PreviewHealth, PreviewState


@dataclass
class Started:
    name: str
    ticket_id: int
    commit: str
    lifetime_s: int


@dataclass
class FakePreviewBackend:
    commits: dict[int, str] = field(default_factory=dict[int, str])  # each ticket's verified commit
    containers: dict[str, PreviewHealth] = field(default_factory=dict[str, PreviewHealth])
    started: list[Started] = field(default_factory=list[Started])
    stopped: list[str] = field(default_factory=list[str])
    start_error: Exception | None = None
    log: str = "build output\nError: something broke"

    async def verified_commit(self, ticket_id: int) -> str | None:
        return self.commits.get(ticket_id)

    async def start(self, *, name: str, ticket_id: int, commit: str, lifetime_s: int) -> None:
        if self.start_error is not None:
            raise self.start_error
        self.started.append(Started(name, ticket_id, commit, lifetime_s))
        self.containers[name] = PreviewHealth(PreviewState.STARTING)

    async def health(self, name: str) -> PreviewHealth:
        return self.containers.get(name, PreviewHealth(PreviewState.MISSING))

    async def logs(self, name: str) -> str:
        return self.log if name in self.containers else ""

    async def stop(self, name: str) -> None:
        self.stopped.append(name)
        self.containers.pop(name, None)

    # What the test makes happen.

    def set(self, name: str, state: PreviewState, exit_code: int | None = None) -> None:
        self.containers[name] = PreviewHealth(state, exit_code)

    def last(self, ticket_id: int) -> str:
        """The name of the ticket's latest started preview."""
        return [s.name for s in self.started if s.ticket_id == ticket_id][-1]

    def running(self) -> set[str]:
        return set(self.containers)
