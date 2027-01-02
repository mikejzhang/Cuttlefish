"""Settings loaded from the environment (and an optional `.env` file).

Every variable has the `CUTTLEFISH_` prefix, for example `CUTTLEFISH_DATABASE_URL`.
Owner configuration such as limits and the pause flag lives in the database
(`settings` table), not here: this is only how the process starts.
"""

from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import make_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CUTTLEFISH_", env_file=".env", extra="ignore")

    # Matches deploy/compose.dev.yml. The `postgresql+psycopg` scheme selects psycopg 3,
    # which SQLAlchemy uses for both its async and sync engines.
    database_url: str = "postgresql+psycopg://cuttlefish:cuttlefish@localhost:5432/cuttlefish"

    # Where each ticket's git working copy lives (ARCHITECTURE.md 4.3). Unset, it is
    # `~/.cuttlefish/workspaces/<database name>`, so worktrees side by side (each with its
    # own database, and so its own ticket IDs) never share a ticket's folder.
    workspaces_dir: Path | None = None

    # The sandbox container (ARCHITECTURE.md 6). Limits are per container.
    sandbox_dockerfile: Path | None = None  # unset: deploy/sandbox/Dockerfile in this checkout
    sandbox_memory: str = "4g"
    sandbox_cpus: float = 2.0
    sandbox_pids: int = 1024
    sandbox_shm: str = "1g"
    sandbox_tmp_size: str = "2g"
    # The longest a sandbox may live. Its main process exits then, so a leaked container
    # stops by itself.
    sandbox_lifetime_s: int = 4 * 60 * 60
    # The longest a test run (`run_tests` and each of verify's checks) may take.
    sandbox_test_timeout_s: int = 15 * 60
    # Command output kept per command: the start and the end, half each.
    sandbox_output_limit_bytes: int = 256 * 1024
    # How long a single Docker API call may take; image builds take minutes.
    docker_timeout_s: int = 1800

    # The API (`cuttlefish-api`). Worktrees running side by side each set their own port.
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    # The key shared with the target app for its identity tokens (target app contract,
    # section 4), at least 32 bytes. The API won't start without it.
    identity_key: SecretStr | None = None
    # The target app's user ID of the owner (ADR-0009).
    owner_id: str | None = None
    # Signs the session cookie. The API won't start without it.
    session_secret: SecretStr | None = None
    session_max_age_s: int = 8 * 60 * 60
    # Send the session cookie only over HTTPS. Turn off for local development over http.
    cookie_secure: bool = True
    # The largest screenshot a report may carry.
    screenshot_max_bytes: int = 5 * 1024 * 1024
    # The built portal (`pnpm build` in portal/), served by the API.
    portal_dist: Path = Path(__file__).resolve().parents[3] / "portal" / "dist"

    # The model every stage uses (spec 13.3: one model until the first full eval).
    # `anthropic:<model id>` calls the Claude API; `fake:<path>` loads a scripted fake
    # model from a YAML file, for tests and offline runs (cuttlefish.gateway.fake).
    model: str = "anthropic:claude-opus-5-5"
    # Only the worker needs it. If unset, the SDK looks in its usual places
    # (ANTHROPIC_API_KEY, an `ant auth login` profile).
    anthropic_api_key: SecretStr | None = None
    # The most output tokens one model call may produce. The budget check prices every
    # call at this many, so lower values let more calls through near the limit.
    max_output_tokens: int = 16_000
    # How hard the model thinks and works (`output_config.effort`): low, medium, high,
    # xhigh or max. Thinking tokens are output, so `max_output_tokens` caps them too.
    stage_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    triage_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"

    # The agent's tools and loop (ARCHITECTURE.md 5). Tool output longer than the limit
    # keeps its start and end, so the context stays small (tuned in milestone 3).
    tool_output_limit_chars: int = 20_000
    # The longest one `run_command` may take; test runs use sandbox_test_timeout_s.
    tool_command_timeout_s: int = 10 * 60
    # Model turns in one pass of the model and tools loop before it stops by itself.
    # A backstop against a model that never finishes; spend limits still apply first.
    loop_turn_limit: int = 60
    # Tries Specify gets at a test that fails on the original code (spec 7.3), counted
    # afresh on each Specify run. Owner-configurable later (7.9).
    specify_try_limit: int = 3
    # Files listed in the repository overview at the start of each stage's prompt. A
    # larger repository is listed up to this many, and the model uses list_files.
    repo_overview_files: int = 2_000

    # The worker (`cuttlefish-worker`). Specify clones the target app from
    # `target_app_source` (a local path or URL) at `target_app_commit`; in milestone 4
    # the API's mirror of the repository replaces it (ARCHITECTURE.md 6).
    target_app_source: str | None = None
    target_app_commit: str = "HEAD"
    # How often the worker looks for queued and new tickets when it has nothing to do.
    worker_poll_seconds: float = 2.0
    # Triage answers in a sentence, so its call needs little output (spec 7.2).
    triage_max_tokens: int = 1_000
    # Classifying a rejection comment is one short structured answer too (7.7).
    classify_max_tokens: int = 1_000
    classify_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"

    # GitHub (ADR-0010): only the API uses these. The API signs in as the GitHub App
    # installed on the target app's repository, keeps a mirror of it, opens pull requests
    # and follows them. Without the app ID, private key and repository, it does none of
    # that. Setup: docs/github-app-setup.md.
    github_app_id: str | None = None
    github_app_private_key: SecretStr | None = None  # the PEM text, not a path
    github_repository: str | None = None  # owner/name
    github_webhook_secret: SecretStr | None = None
    github_api_url: str = "https://api.github.com"
    # Where git fetches and pushes. Unset: https://github.com/<repository>.git.
    github_git_url: str | None = None
    # The bare mirror of the target app that the API fetches into and the worker reads
    # (ARCHITECTURE.md 6). Unset: ~/.cuttlefish/mirrors/<database name>, like the
    # workspaces, so worktrees side by side keep their own.
    mirror_dir: Path | None = None
    # How often the API opens pull requests for approved tickets.
    github_poll_seconds: float = 5.0
    # How often the API refreshes the mirror and checks open pull requests, catching any
    # webhook it missed (ADR-0010).
    github_sync_seconds: float = 300.0
    # The portal's public address, for links in pull requests. No trailing slash.
    public_url: str = "http://localhost:5173"

    @property
    def github_configured(self) -> bool:
        return bool(self.github_app_id and self.github_app_private_key and self.github_repository)

    def resolved_mirror_dir(self) -> Path:
        if self.mirror_dir is not None:
            return self.mirror_dir
        return Path.home() / ".cuttlefish" / "mirrors" / self.database_name

    def resolved_github_git_url(self) -> str:
        if self.github_git_url is not None:
            return self.github_git_url
        return f"https://github.com/{self.github_repository}.git"

    # Previews (spec 7.6, ARCHITECTURE.md 6): a running copy of the app for each verified
    # change. Each is at `preview-<ticket>.<database name>.<preview_domain>`, so worktrees
    # side by side never reach each other's. `*.localhost` needs no DNS in development.
    preview_domain: str = "localhost"
    # The Docker network previews join. It must be internal (no route out), and Traefik
    # joins it to reach them; deploy/compose.dev.yml creates it.
    preview_network: str = "cuttlefish-previews"
    # Build, seed and start must make the app healthy within this time.
    preview_start_timeout_s: int = 10 * 60
    preview_memory: str = "2g"
    preview_cpus: float = 1.0
    preview_pids: int = 512
    preview_tmp_size: str = "1g"
    # At most this many previews run at once; starting another stops the oldest (7.6).
    preview_limit: int = 3
    # How visitors reach previews through Traefik: `http://<address>:8080` in
    # development (deploy/compose.dev.yml); unset the port for 80 or 443.
    preview_scheme: Literal["http", "https"] = "http"
    preview_public_port: int | None = 8080
    # Where Traefik reaches the API to check each preview request (forward auth). Unset,
    # it is this API's port on the Docker host.
    preview_auth_url: str | None = None
    # How long the link from the portal to a preview is valid: just long enough for the
    # redirect, since it travels in a URL.
    preview_token_ttl_s: int = 60
    # The portal's address, where a visitor without a valid preview cookie is sent.
    # Unset, it is this API's own address.
    portal_url: str | None = None

    @property
    def database_name(self) -> str:
        return make_url(self.database_url).database or "cuttlefish"

    def resolved_workspaces_dir(self) -> Path:
        if self.workspaces_dir is not None:
            return self.workspaces_dir
        return Path.home() / ".cuttlefish" / "workspaces" / self.database_name


def get_settings() -> Settings:
    return Settings()
