"""`cuttlefish-eval` (or `python -m cuttlefish.evaluation`): the evaluation command.

    cuttlefish-eval --tier smoke --source ../cuttlefish-standin   # run a tier, write a report
    cuttlefish-eval check                                          # is every planted bug valid?
    cuttlefish-eval check --bug list-hides-in-progress

A tier run uses the real model and Docker sandboxes, in the eval database
(`<database name>_eval`), which it drops and recreates first. Its report is written to
eval/reports/, which git ignores unless a report is added on purpose (`git add -f`).
"""

import asyncio
import logging
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Annotated

import typer

from cuttlefish.config import get_settings
from cuttlefish.evaluation.check import check_material, render
from cuttlefish.evaluation.config import load_config, tier_bugs
from cuttlefish.evaluation.database import eval_environment, reset_database, reset_workspaces
from cuttlefish.evaluation.material import MaterialError, load_material
from cuttlefish.evaluation.report import Report, write_report
from cuttlefish.evaluation.runner import Evaluation, RunPlan, run_evaluation
from cuttlefish.evaluation.scoring_sandbox import DockerScoring
from cuttlefish.evaluation.tagging import EvalTagger
from cuttlefish.tracing import setup_tracing
from cuttlefish.worker.__main__ import LOG_FORMAT

# Under the home folder, which Docker Desktop shares with containers by default.
WORK_BASE = Path.home() / ".cuttlefish" / "eval"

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


BugOption = Annotated[list[str] | None, typer.Option(help="Only this bug (repeatable).")]
KeepOption = Annotated[bool, typer.Option(help="Keep the clones afterwards, for debugging.")]


@app.callback(invoke_without_command=True)
def _main(
    ctx: typer.Context,
    tier: Annotated[
        str | None, typer.Option(help="Run this tier from eval/config.yml: smoke or full.")
    ] = None,
    bug: BugOption = None,
    source: SourceOption = None,
    keep: KeepOption = False,
) -> None:
    """Measure Cuttlefish on planted bugs in the target app (spec 10)."""
    if ctx.invoked_subcommand is not None:
        return
    if tier is None:
        typer.echo(ctx.get_help())
        raise typer.Exit(2)
    _run_tier(tier, bug or [], source, keep=keep)


def _run_tier(name: str, only: list[str], source: str | None, *, keep: bool) -> None:
    try:
        material, config = load_material(), load_config()
        tier = config.tier(name)
        bug_ids = tier_bugs(material, tier, only)
    except (MaterialError, KeyError) as error:
        typer.echo(str(error.args[0] if isinstance(error, KeyError) else error), err=True)
        raise typer.Exit(2) from error

    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    run_id = uuid.uuid4().hex[:12]
    os.environ.update(eval_environment(get_settings(), tier.model, run_id))
    settings = get_settings()
    provider = setup_tracing("cuttlefish-eval")
    provider.add_span_processor(EvalTagger())
    WORK_BASE.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix=f"{name}-", dir=WORK_BASE))
    evaluation = Evaluation(
        material=material,
        plan=RunPlan(
            tier=name,
            bugs=tuple(material.bug(bug_id) for bug_id in bug_ids),
            repeats=tier.repeats,
            control=tier.control,
            triage=tier.triage,
            ticket_spend_limit_usd=tier.ticket_spend_limit_usd,
            control_spend_limit_usd=tier.control_spend_limit_usd,
            triage_spend_limit_usd=tier.triage_spend_limit_usd,
            spend_cap_usd=tier.spend_cap_usd,
            run_timeout_s=tier.run_timeout_minutes * 60,
        ),
        settings=settings,
        source=source or material.lock.repository,
        work_dir=work_dir,
        scoring=DockerScoring(work_dir, image_commit=material.lock.commit),
        run_id=run_id,
    )
    typer.echo(
        f"Running tier {name!r}: {len(bug_ids)} bug(s) x {tier.repeats} on {tier.model}, "
        f"spend cap ${tier.spend_cap_usd}, in {settings.database_name}"
    )
    try:
        report = asyncio.run(_reset_and_run(evaluation))
    finally:
        provider.shutdown()  # sends the spans still waiting to be exported
        if keep:
            typer.echo(f"Clones kept in {work_dir}")
        else:
            shutil.rmtree(work_dir, ignore_errors=True)
    json_path, md_path = write_report(report, material.root / "reports")
    typer.echo(_summary(report))
    typer.echo(f"Report: {md_path}\n        {json_path}")


async def _reset_and_run(evaluation: Evaluation) -> Report:
    await reset_database(evaluation.settings.database_url)
    # Each run's folder sits in the evaluation's; the earlier runs' go with the database.
    reset_workspaces(evaluation.settings.resolved_workspaces_dir().parent)
    evaluation.settings.resolved_workspaces_dir().mkdir()
    return await run_evaluation(evaluation)


def _summary(report: Report) -> str:
    lines = [f"Total cost ${report.total_cost_usd:.2f}"]
    for metric in report.metrics:
        if metric.measured and metric.key in {"fix_rate", "specification_rate", "triage_accuracy"}:
            lines.append(f"{metric.label} ({metric.arm}): {metric.value:.0%} of {metric.n}")
    lines += [f"Not run: {row.bug_id} {row.repeat}: {row.why}" for row in report.not_run]
    return "\n".join(lines)


@app.command()
def check(
    bug: BugOption = None,
    source: SourceOption = None,
    regression: Annotated[
        bool, typer.Option(help="Also check that the hidden regression tests pass.")
    ] = True,
    keep: KeepOption = False,
) -> None:
    """Check every planted bug in real sandboxes: its patch applies, it slips past the
    visible suite, and its referee tests fail on the buggy version and pass on the
    pinned one. Exits with status 1 if any check fails."""
    try:
        material = load_material()
    except MaterialError as error:
        typer.echo(f"Invalid evaluation material: {error}", err=True)
        raise typer.Exit(2) from error

    WORK_BASE.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix="check-", dir=WORK_BASE))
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
