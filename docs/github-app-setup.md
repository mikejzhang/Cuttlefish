# Setting up the GitHub App

Cuttlefish acts on the target app's repository as a **GitHub App** ([ADR-0010](adr/0010-github-app.md)). Only the API uses it. The API keeps a mirror of the repository, pushes a branch for each approved fix, opens the pull request, and learns when the owner merges or closes it. The worker never talks to GitHub; it reads the mirror.

You do this once per target app. It takes about ten minutes.

## 1. Create the App

On GitHub: **Settings → Developer settings → GitHub Apps → New GitHub App** (under your account, or the organisation that owns the target app).

| Field | Value |
| --- | --- |
| GitHub App name | Anything unique, for example `cuttlefish-<your name>`. Pull requests appear under this name. |
| Homepage URL | The portal's address, or the Cuttlefish repository. |
| Webhook | **Active**. |
| Webhook URL | `<public API address>/api/github/webhook`. Locally, see section 5. |
| Webhook secret | A long random string, for example from `openssl rand -hex 32`. Keep it for `CUTTLEFISH_GITHUB_WEBHOOK_SECRET`. |
| Repository permissions | **Contents: Read and write**, **Pull requests: Read and write**. Metadata: Read-only is added automatically. Nothing else. |
| Subscribe to events | **Pull request**. |
| Where can this App be installed? | Only on this account. |

Create it. On the App's page:
- note the **App ID**;
- under **Private keys**, **Generate a private key**. A `.pem` file downloads. It is the App's password: keep it out of git, and delete the download once the key is in your settings.

## 2. Install it on the target app's repository

On the App's page: **Install App**, pick the account, then **Only select repositories** and choose the target app's repository (for the demo, `cuttlefish-standin`). Cuttlefish finds the installation by itself, so there is no installation ID to copy.

## 3. Settings

The API reads these (`cuttlefish/src/cuttlefish/config.py`). Without the first three, it does no GitHub work at all.

| Setting | What |
| --- | --- |
| `CUTTLEFISH_GITHUB_APP_ID` | The App ID from step 1. |
| `CUTTLEFISH_GITHUB_APP_PRIVATE_KEY` | The whole content of the `.pem` file, not its path. In `cuttlefish/.env`, put it in double quotes with its line breaks as they are. |
| `CUTTLEFISH_GITHUB_REPOSITORY` | The target app's repository, `owner/name`. |
| `CUTTLEFISH_GITHUB_WEBHOOK_SECRET` | The webhook secret from step 1. |
| `CUTTLEFISH_MIRROR_DIR` | Where the API keeps its bare mirror of the repository. Default: `~/.cuttlefish/mirrors/<database name>`. |
| `CUTTLEFISH_PORTAL_URL` | The portal's address, for the links in pull requests (shared with previews). Unset, it is the API's own address, which serves the built portal. |
| `CUTTLEFISH_GITHUB_POLL_SECONDS` | How often the API opens pull requests for approved tickets. Default 5. |
| `CUTTLEFISH_GITHUB_SYNC_SECONDS` | How often the API refreshes the mirror and checks open pull requests, catching missed webhooks. Default 300. |
| `CUTTLEFISH_GITHUB_API_URL`, `CUTTLEFISH_GITHUB_GIT_URL` | Only for tests or GitHub Enterprise. Leave them unset. |

The installation token the App gets is kept in memory only. Git receives it through environment variables, never in a URL, a command line or a file.

## 4. Point the worker at the mirror

The worker must read the target app from the mirror, not from GitHub:

```
CUTTLEFISH_TARGET_APP_SOURCE=<the mirror folder>   # the same path as CUTTLEFISH_MIRROR_DIR
CUTTLEFISH_TARGET_APP_COMMIT=HEAD                 # the default branch, as last fetched
```

The API creates the mirror on its first refresh: when it starts with GitHub configured, when a ticket is approved, and every `CUTTLEFISH_GITHUB_SYNC_SECONDS`. Start the API before the worker's first ticket.

## 5. Webhooks on your own computer

GitHub can't reach `localhost`. Either:
- **Rely on the periodic check.** Without webhooks, the API still notices a merge or close within `CUTTLEFISH_GITHUB_SYNC_SECONDS`. Set it to 30 for a demo.
- **Or forward webhooks** through a tunnel, for example [smee.io](https://smee.io): create a channel, use its address as the App's webhook URL, and run `npx smee-client --url <channel> --target http://localhost:8000/api/github/webhook`.

## Checking it works

With the settings in `cuttlefish/.env`, from `cuttlefish/`:

```
uv run python -c "import asyncio; from cuttlefish.config import get_settings; from cuttlefish.github.mirror import refresh_mirror; print(asyncio.run(refresh_mirror(get_settings())))"
```

It prints the head commit of the default branch. A `401` means the App ID or key is wrong; a `404` on `/installation` means the App isn't installed on that repository.
