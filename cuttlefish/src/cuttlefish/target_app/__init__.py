"""The target app as Cuttlefish sees it: its `.cuttlefish.yml` and path rules.

config = load_target_app_config(repo)
config.rules.is_editable("src/lib/dates.ts")   # True
config.rules.is_editable("src/db/schema.ts")   # False: protected wins
"""

from cuttlefish.target_app.config import (
    CONFIG_FILE,
    App,
    Commands,
    Runtime,
    TargetAppConfig,
    TargetAppConfigError,
    load_target_app_config,
    parse_target_app_config,
)
from cuttlefish.target_app.paths import ALWAYS_PROTECTED, InvalidPath, PathRules, normalise_path

__all__ = [
    "ALWAYS_PROTECTED",
    "CONFIG_FILE",
    "App",
    "Commands",
    "InvalidPath",
    "PathRules",
    "Runtime",
    "TargetAppConfig",
    "TargetAppConfigError",
    "load_target_app_config",
    "normalise_path",
    "parse_target_app_config",
]
