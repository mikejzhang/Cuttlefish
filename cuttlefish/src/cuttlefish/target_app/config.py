"""The target app's `.cuttlefish.yml` (docs/target-app-contract.md, section 1)."""

from pathlib import Path
from typing import Annotated, Literal, Self, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from cuttlefish.target_app.paths import PathRules, normalise_path

CONFIG_FILE = ".cuttlefish.yml"

# Contract 2 only adds the button and the identity token, which the file doesn't mention,
# so both versions share one schema.
SUPPORTED_CONTRACTS = (1, 2)


class TargetAppConfigError(Exception):
    """`.cuttlefish.yml` is missing or invalid."""


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Runtime(_Model):
    node: Annotated[str, Field(pattern=r"^\d+(\.\d+){0,2}$")]  # a Node.js version, e.g. "22"
    package_manager: Literal["pnpm", "npm", "yarn"]


NonEmpty = Annotated[str, Field(min_length=1)]


class Commands(_Model):
    install: NonEmpty
    build: NonEmpty
    start: NonEmpty
    seed: NonEmpty
    test: NonEmpty
    test_unit: NonEmpty
    test_e2e: NonEmpty
    test_file: NonEmpty  # contains `{path}`
    lint: NonEmpty
    typecheck: NonEmpty

    @field_validator("test_file")
    @classmethod
    def _has_path_placeholder(cls, value: str) -> str:
        if "{path}" not in value:
            raise ValueError("must contain {path}")
        return value


class App(_Model):
    health_path: Annotated[str, Field(pattern=r"^/")]


class TargetAppConfig(_Model):
    contract: Literal[1, 2]
    runtime: Runtime
    commands: Commands
    app: App
    editable: Annotated[tuple[NonEmpty, ...], Field(min_length=1)]
    acceptance_tests_dir: str
    protected: tuple[NonEmpty, ...]

    @field_validator("acceptance_tests_dir")
    @classmethod
    def _normalise_dir(cls, value: str) -> str:
        return normalise_path(value.rstrip("/"))

    @property
    def rules(self) -> PathRules:
        return PathRules(
            editable=self.editable,
            protected=self.protected,
            acceptance_tests_dir=self.acceptance_tests_dir,
        )

    @classmethod
    def parse(cls, text: str, source: str = CONFIG_FILE) -> Self:
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as error:
            raise TargetAppConfigError(f"{source} is not valid YAML: {error}") from error
        if not isinstance(data, dict):
            raise TargetAppConfigError(f"{source} must be a mapping")
        contract = cast(dict[str, object], data).get("contract")
        if contract not in SUPPORTED_CONTRACTS:
            raise TargetAppConfigError(
                f"{source} follows contract {contract!r}; supported: {SUPPORTED_CONTRACTS}"
            )
        try:
            return cls.model_validate(data)
        except ValidationError as error:
            raise TargetAppConfigError(f"{source} is invalid: {error}") from error


def parse_target_app_config(text: str, source: str = CONFIG_FILE) -> TargetAppConfig:
    """Parse the file's text, for example as read from a commit with `git show`."""
    return TargetAppConfig.parse(text, source)


def load_target_app_config(repo: Path) -> TargetAppConfig:
    """Load `.cuttlefish.yml` from the root of a target app's repository."""
    path = repo / CONFIG_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise TargetAppConfigError(f"{path} not found") from error
    return parse_target_app_config(text, str(path))
