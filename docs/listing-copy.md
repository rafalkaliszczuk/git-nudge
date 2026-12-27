# Prepared package and container listing copy

This file holds matching English copy for external package and container listings. It is a draft for maintainers to reuse when those listings are next edited; it does not update PyPI, Docker Hub, or another external service.

## Short description

Scan GitLab merge requests and send stale-review reminders to Slack.

## Long description

GitNudge scans open merge requests in one configured GitLab project and selects requests that have not been updated within a configurable number of days. Review the selection with the read-only `scan --dry-run` command, then explicitly run `scan` to send a formatted Slack reminder through an incoming webhook. The offline `demo` command previews synthetic data without GitLab or Slack requests.

Current support is GitLab merge requests and optional Slack webhook delivery. GitLab Self-Managed is supported through a configurable API base URL. GitHub pull request scanning and other providers are not implemented.

## Listing facts

- Python 3.11 or newer; Docker image available.
- One GitLab project ID is configured for each scan.
- Read-only preview requires a GitLab token with `read_api` access and project read permission.
- Slack credentials are needed only for delivery, never for `demo` or `scan --dry-run`.
- `GITLAB_API_URL` is optional and defaults to `https://gitlab.com/api/v4`.
