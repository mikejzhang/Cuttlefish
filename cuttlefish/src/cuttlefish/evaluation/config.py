"""The evaluation's tiers, from `eval/config.yml` (spec 10, 13.3).

Each tier names its model, which bugs it runs and how often, whether the control runs,
and its spending: a spend limit for each kind of ticket it creates, and a cap for the
whole run. The gateway never lets a ticket spend past its limit, so a run that starts
only what its remaining cap covers at those limits can never go over the cap.

    config = load_config()
    tier = config.tier("smoke")
    bug_ids = tier_bugs(material, tier)
"""

from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from cuttlefish.evaluation.material import EVAL_DIR, Material, MaterialError
from cuttlefish.gateway import UnknownModel, price_of

CONFIG_FILE = "config.yml"


class Tier(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str  # as CUTTLEFISH_MODEL: anthropic:<model id>
    # "all", or a tier name that bugs list in their bug.yml `tiers`.
    bugs: str
    repeats: int = Field(ge=1)
    control: bool
    triage: bool
    ticket_spend_limit_usd: Decimal = Field(gt=0)  # each planted bug's ticket
    control_spend_limit_usd: Decimal = Field(gt=0)  # each control call's ticket
    triage_spend_limit_usd: Decimal = Field(gt=0)  # each labelled triage request's ticket
    spend_cap_usd: Decimal = Field(gt=0)  # the whole run
    run_timeout_minutes: float = Field(gt=0)  # each ticket, from filing to its last state

    @field_validator("model")
    @classmethod
    def _priced_model(cls, value: str) -> str:
        kind, _, model = value.partition(":")
        if kind != "anthropic" or not model:
            raise ValueError("must be anthropic:<model id>")
        try:
            price_of(model)
        except UnknownModel as error:
            raise ValueError(str(error)) from error
        return value


class EvalConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tiers: dict[str, Tier]

    def tier(self, name: str) -> Tier:
        try:
            return self.tiers[name]
        except KeyError:
            raise KeyError(f"no tier {name!r}; known: {', '.join(self.tiers)}") from None


def load_config(root: Path = EVAL_DIR) -> EvalConfig:
    path = root / CONFIG_FILE
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return EvalConfig.model_validate(data)
    except FileNotFoundError:
        raise MaterialError(path, "missing") from None
    except (yaml.YAMLError, ValidationError) as error:
        raise MaterialError(path, str(error)) from error


def tier_bugs(material: Material, tier: Tier, only: Sequence[str] = ()) -> tuple[str, ...]:
    """The ids of the bugs a tier runs: all, or those whose bug.yml lists the tier;
    narrowed to `only` when given (each of which must be a known bug)."""
    if only:
        return tuple(material.bug(bug_id).id for bug_id in only)
    if tier.bugs == "all":
        return material.bug_ids
    return tuple(bug.id for bug in material.bugs if tier.bugs in bug.spec.tiers)
