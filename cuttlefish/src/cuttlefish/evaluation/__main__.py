"""`cuttlefish-eval` (or `python -m cuttlefish.evaluation`): the evaluation command.

cuttlefish-eval check                      # is every planted bug valid?
cuttlefish-eval check --bug list-hides-in-progress --source ../cuttlefish-standin
"""

import asyncio
import shutil
import tempfile
from pathlib import Path
from typing import Annotated

import typer

from cuttlefish.evaluation.check import check_material, render
from cuttlefish.evaluation.material import MaterialError, load_material
from cuttlefish.evaluation.scoring_sandbox import DockerScoring

app = typer.Typer(
    help="Measure Cuttlefish on planted bugs in the target app (spec 10).",
    no_args_is_help=True,
    add_completion=False,
)

SourceOption = Annotated[
    str | None,
    typer.Option(
        help="Where to clone the target app from: a local clone or a URL. "
        "Defaults to the repository in eval/target-app.lock.",
    ),
]


@app.callback()
def _main() -> None:
    """Measure Cuttlefish on planted bugs in the target app (spec 10)."""


@app.command()
def check(
    bug: Annotated[list[str] | None, typer.Option(help="Check only this bug (repeatable).")] = None,
    source: SourceOption = None,
    regression: Annotated[
        bool, typer.Option(help="Also check that the hidden regression tests pass.")
    ] = True,
    keep: Annotated[bool, typer.Option(help="Keep the clones afterwards, for debugging.")] = False,
) -> None:
    """Check every planted bug in real sandboxes: its patch applies, it slips past the
    visible suite, and its referee tests fail on the buggy version and pass on the
    pinned one. Exits with status 1 if any check fails."""
    try:
        material = load_material()
    except MaterialError as error:
        typer.echo(f"Invalid evaluation material: {error}", err=True)
        raise typer.Exit(2) from error

    # Under the home folder, which Docker Desktop shares with containers by default.
    base = Path.home() / ".cuttlefish" / "eval"
    base.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix="check-", dir=base))
    try:
        report = asyncio.run(
            check_material(
                material,
                source=source or material.lock.repository,
                work_dir=work_dir,
                scoring=DockerScoring(work_dir, image_commit=material.lock.commit),
                bug_ids=bug or (),
                regression=regression,
            )
        )
    except KeyError as error:
        typer.echo(error.args[0], err=True)
        raise typer.Exit(2) from error
    finally:
        if keep:
            typer.echo(f"Clones kept in {work_dir}")
        else:
            shutil.rmtree(work_dir, ignore_errors=True)
    typer.echo(render(report))
    if not report.passed:
        raise typer.Exit(1)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
