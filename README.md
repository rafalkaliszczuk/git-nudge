# ⏳ git-nudge

[![CI/CD Pipeline](https://github.com/rafalkaliszczuk/git-nudge/actions/workflows/ci.yml/badge.svg)](https://github.com/rafalkaliszczuk/git-nudge/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Docker Image](https://img.shields.io/badge/docker-rkali77/git--nudge-blue.svg)](https://hub.docker.com/r/rkali77/git-nudge)

**git-nudge** scans open merge requests in one configured GitLab project and can send a formatted Slack reminder for requests that have not been updated within a chosen number of days. The scan is read-only. Slack delivery is a separate command.

## First run: offline demo

Run the bundled example before configuring any service:

```bash
git-nudge demo
```

The demo uses three synthetic merge requests and a fixed reference time. It does not read `.env`, contact GitLab, or post to Slack, even when credentials are already set. Its output uses the same report formatter as Slack delivery. A shortened sample result is:

```text
GitNudge demo — bundled synthetic data; no API or Slack delivery
Reference time: 2026-03-10T12:00:00+00:00
Stale cutoff: 2026-03-08T12:00:00+00:00

⏳ *GitNudge* found 2 stale requests with no updates for 2+ days.
Add deterministic invoice export
Document the quarterly close checklist

INCLUDED — Add deterministic invoice export: ... on or before the 2-day cutoff.
INCLUDED — Document the quarterly close checklist: ... on or before the 2-day cutoff.
RECENT — Improve payment retry handling: ... after the 2-day cutoff.
```

### Preview one GitLab project without delivery

`git-nudge scan --dry-run` reads open merge requests and prints IDs, totals, and selection reasons. It does not need a Slack webhook and never sends a Slack request. For this step, set:

- `GITLAB_TOKEN`: a GitLab access token with `read_api` scope and permission to read the project.
- `GITLAB_PROJECT_ID`: the project ID to scan.
- `GITLAB_API_URL`: optional API base URL; defaults to `https://gitlab.com/api/v4`. For GitLab Self-Managed, use a URL such as `https://gitlab.example.com/api/v4`.
- `STALE_THRESHOLD_DAYS` and `REQUESTS_DISPLAY_LIMIT`: optional integer settings; defaults are `2` and `5`.

Start from the safe template, then put real values only in your ignored local `.env` file:

```bash
cp .env.sample .env
```

Edit `.env` with the variables above, then preview:

```bash
git-nudge scan --dry-run
```

GitNudge counts each unique merge request once, using the GitLab instance, project ID, and merge request IID as its identity. If overlapping pages return different copies, the most recently updated copy is used. Conflicting copies with the same update time fail the scan rather than producing an ambiguous report.

Draft merge requests are skipped by default before age filtering and display limiting. GitLab's `draft` field and legacy `work_in_progress` field are recognized, as are titles beginning with `Draft:` or `WIP:`. The display limit applies only to non-draft requests, so old drafts cannot hide active requests.

Dry-run prints one `Totals` line with `scanned`, `included`, `displayed`, `skipped_drafts`, `overflow`, and `excluded_recent` counts. `skipped_drafts` counts drafts filtered out, `overflow` counts eligible non-drafts beyond the display limit, and `excluded_recent` counts non-drafts updated after the cutoff. These counters describe the preview; Slack message formatting is unchanged.

`Totals: scanned=0, included=0, displayed=0, skipped_drafts=0, overflow=0, excluded_recent=0` is a successful empty scan: GitLab returned no open merge requests. If `scanned` is positive but `included=0`, the requests may be newer than the configured threshold or may all be drafts. Set `STALE_THRESHOLD_DAYS=0` to preview all open non-draft requests; this does not include drafts. A failed scan exits with status `1` and a sanitized message naming the page and failure phase or HTTP status. Check that the project ID belongs to the configured instance, the token can read it, the API URL ends in `/api/v4`, and the instance is reachable. A failed or incomplete scan does not send a partial report.

### Explicitly deliver the report

Only run this after reviewing the dry-run result. Normal `scan` reads the same project and posts one report to Slack when at least one request qualifies:

```bash
git-nudge scan
```

Delivery needs the two GitLab variables above plus `SLACK_WEBHOOK_URL`, an incoming Slack webhook URL. If the scan completes with no qualifying requests, GitNudge exits successfully without posting. `git-nudge` with no command has the same delivery behavior and is suitable for a scheduled job.

## Install with pip

The repository is the source of truth for installation; these instructions do not assume a PyPI release. Python 3.11 or newer and Git are required. The following installs the current `main` branch; use a reviewed full commit SHA after `@` when you need to repeat the exact same source revision.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install "git+https://github.com/rafalkaliszczuk/git-nudge.git@main"
git-nudge demo
```

For Git Bash on Windows, activate with `.venv/Scripts/activate`. Installing needs Git and network access to the repository and Python package index, but no GitLab or Slack credentials. The offline demo also needs no credentials. For a live preview or delivery, create `.env` from `.env.sample` as shown above; the application loads `.env` from the current directory.

## Run the Docker image

The image entry point is `git-nudge`. Copy the sample to an ignored local env file and replace the placeholders before a scan:

```bash
cp .env.sample git-nudge.env
```

The image accepts the same variables. A demo and read-only preview look like this:

```bash
docker run --rm rkali77/git-nudge:latest demo
docker run --rm --env-file ./git-nudge.env rkali77/git-nudge:latest scan --dry-run
```

After reviewing the preview, delivery is an explicit command:

```bash
docker run --rm --env-file ./git-nudge.env rkali77/git-nudge:latest scan
```

`latest` is mutable. For a repeatable container run, use an image digest you have verified, for example `rkali77/git-nudge@sha256:<verified-digest>`. Docker needs the image locally or must pull it; once the image is available, `demo` makes no GitLab or Slack requests.

## Add a job to an existing GitLab pipeline

Add `notify` to your existing `stages` list, or replace it with a stage your pipeline already uses. Add this job to the existing `.gitlab-ci.yml`:

```yaml
stale-mr-nudge:
  stage: notify
  image:
    name: rkali77/git-nudge:latest
    entrypoint: [""]
  script:
    - git-nudge scan
  rules:
    - if: '$CI_PIPELINE_SOURCE == "schedule"'
    - if: '$CI_PIPELINE_SOURCE == "web"'
```

The schedule rule runs the job when a pipeline schedule starts a pipeline. Create or edit that schedule in **Build > Pipeline schedules** and choose its cron interval and target branch; GitNudge itself does not create schedules. The `web` rule runs the job when someone starts a pipeline with **Build > Pipelines > New pipeline**. No pipeline schedule means no recurring run.

In **Settings > CI/CD > Variables**, set `GITLAB_TOKEN` (a `read_api` token that can read the project), `GITLAB_PROJECT_ID`, and `SLACK_WEBHOOK_URL`. Set `GITLAB_API_URL` only for a non-default instance, and optionally set `STALE_THRESHOLD_DAYS` and `REQUESTS_DISPLAY_LIMIT`. Keep credentials in masked CI variables, not in YAML; if variables are protected, the schedule's target branch must also be protected.

## Configuration

`.env.sample` contains synthetic placeholders and is safe to copy. Never commit a filled-in `.env` or `git-nudge.env` file.

| Variable | Required for | Default | Description |
| --- | --- | --- | --- |
| `GITLAB_TOKEN` | Preview and delivery | — | Token with `read_api` access to the project. |
| `GITLAB_PROJECT_ID` | Preview and delivery | — | One GitLab project to scan. |
| `GITLAB_API_URL` | Neither | `https://gitlab.com/api/v4` | Optional API base URL for GitLab Self-Managed. |
| `SLACK_WEBHOOK_URL` | Delivery only | — | Slack incoming webhook. Not used by `demo` or `scan --dry-run`. |
| `STALE_THRESHOLD_DAYS` | Neither | `2` | Minimum whole days since last update; `0` includes every open non-draft request. |
| `REQUESTS_DISPLAY_LIMIT` | Neither | `5` | Maximum requests shown in one Slack report; must be at least `1`. |

Blank values and invalid integers for the numeric settings fail before any service request.

## Current support

GitNudge currently scans open merge requests from one GitLab project per run and can deliver a report to Slack through an incoming webhook. GitHub pull request scanning and other providers are not implemented. See [prepared package and container listing copy](docs/listing-copy.md) for matching external descriptions; those services are not edited by this repository guide.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the offline first-run check, clean environment setup, and full contributor checks.

## License

Distributed under the MIT License. See [LICENSE](LICENSE) for more information.
