# ⏳ git-nudge

[![CI/CD Pipeline](https://github.com/rafalkaliszczuk/git-nudge/actions/workflows/ci.yml/badge.svg)](https://github.com/rafalkaliszczuk/git-nudge/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Docker Image](https://img.shields.io/badge/docker-rkali77/git--nudge-blue.svg)](https://hub.docker.com/r/rkali77/git-nudge)

**git-nudge** is a lightweight, modular automation tool designed to remind your team about inactive Merge Requests (MRs) or Pull Requests (PRs). It sends clean, actionable reports to your communication channels (like Slack), ensuring no code review is left behind.

---

## ✨ Features

- 🦊 **GitLab Support**: Fetch stale Merge Requests from any project.
- 🐙 **GitHub Support**: Coming soon! 🚀
- 💬 **Slack Integration**: Beautifully formatted Slack blocks with author and assignee info.
- 🕒 **Smart Filtering**: Only notify about requests inactive for a specific number of days.
- 📦 **Docker Ready**: Run it anywhere without Python dependency.
- 🛠️ **Modular Architecture**: Easy to add new providers or notifiers (Discord, Teams).

---

## 🚀 Quick Start

### Docker (Recommended)
Run it immediately using Docker (replace with your variables or use `.env` file):

```bash
docker run --env-file .env rkali77/git-nudge:latest
```

### Manual Installation
```bash
pip install git+https://github.com/rafalkaliszczuk/git-nudge.git
git-nudge
```

### Command-Line Options
Inspect the command without loading delivery settings:

```bash
git-nudge --help
git-nudge --version
```

Evaluate a sample report without connecting to GitLab or Slack:

```bash
git-nudge demo
```

The demo uses bundled synthetic merge requests and a fixed reference time. It prints the same report formatting used for Slack delivery, then explains why each sample request is included or considered recent. It does not load `.env` files or make network requests, even when delivery credentials are present in the environment.

Preview which merge requests a scan would include without sending a Slack notification:

```bash
git-nudge --dry-run
git-nudge scan --dry-run
```

Dry-run requires `GITLAB_TOKEN` and `GITLAB_PROJECT_ID`, but not `SLACK_WEBHOOK_URL`. It prints the project and merge request identifiers, UTC cutoff, selection order, totals, and inclusion, exclusion, or display-limit reasons. It omits merge request titles, usernames, credentials, and webhook URLs. The preview uses the same scan and report plan as delivery.

The scheduled report still runs when `git-nudge` or `git-nudge scan` is invoked without `--dry-run`. Unknown options and subcommands are rejected with usage information before delivery settings are loaded. The demo remains offline and does not load delivery settings.

Before changing a scheduled deployment, follow the [operator release candidate validation guide](docs/operator-release-validation.md) to pin a revision, inspect its CI, verify clean installs, and record rollback inputs.

---

## 🛠️ Configuration

Configure **git-nudge** using environment variables. You can use a `.env` file for local development.

### Core Settings
| Variable | Description | Default |
| :--- | :--- | :--- |
| `STALE_THRESHOLD_DAYS` | Minimum whole days of inactivity before a request is considered stale. `0` includes all open MRs eligible under the other filters; `1` requires at least one day. | `2` |
| `REQUESTS_DISPLAY_LIMIT` | Number of requests to show in one notification (capped at 24 to stay within Slack's block limit) | `5` |

Both settings must be integers. `STALE_THRESHOLD_DAYS` must be zero or greater, and `REQUESTS_DISPLAY_LIMIT` must be at least one. Leaving either setting unset uses its default; setting it to a blank value is an error. GitNudge reports the setting name and exits before contacting GitLab or Slack when a setting is invalid.

For example, `STALE_THRESHOLD_DAYS=0` includes all open MRs returned by GitLab, while `STALE_THRESHOLD_DAYS=1` includes MRs with no updates for at least one day. With the default `STALE_THRESHOLD_DAYS=2`, MRs must have had no updates for at least two days. The default `REQUESTS_DISPLAY_LIMIT=5` shows up to five of the matching requests in a Slack notification.

### 🦊 GitLab Provider
| Variable | Description | Example |
| :--- | :--- | :--- |
| `GITLAB_TOKEN` | Personal Access Token with `read_api` scope | `glpat-XXXXXXXX` |
| `GITLAB_PROJECT_ID` | Your GitLab Project ID | `123456` |
| `GITLAB_API_URL` | Custom GitLab instance URL (optional) | `https://gitlab.example.com/api/v4` |

### 💬 Slack Notifier
| Variable | Description | Example |
| :--- | :--- | :--- |
| `SLACK_WEBHOOK_URL` | Incoming Webhook URL | `https://hooks.slack.com/services/...` |

---

## 🤖 Deployment Examples

### GitLab CI/CD (Scheduled)
Add this to your `.gitlab-ci.yml` to run the nudge every morning using the Docker image:

```yaml
stages:
  - notify

stale-mr-nudge:
  stage: notify
  image:
    name: rkali77/git-nudge:latest
    entrypoint: [""]
  script:
    - git-nudge
  rules:
    - if: $CI_PIPELINE_SOURCE == "schedule"
    - if: $CI_PIPELINE_SOURCE == "web"
```

#### How to set up the Schedule in GitLab:
1. Navigate to your project and go to **Build > Pipeline schedules**.
2. Click **New schedule**.
3. Enter the **Cron** schedule (e.g., `0 9 * * 1-5` for 9:00 AM every weekday).
4. Select the **Target branch** (e.g., `main`).
5. Click **Save pipeline schedule**.
6. **Important**: Go to **Settings > CI/CD > Variables** and add all required variables (`GITLAB_TOKEN`, `SLACK_WEBHOOK_URL`, etc.) so the pipeline can access them.

For more details, see the official [GitLab Pipeline Schedules documentation](https://docs.gitlab.com/ee/ci/pipelines/schedules.html).

---

## 🧪 Development & Testing

We use [uv](https://github.com/astral-sh/uv) for fast, reliable dependency management.

```bash
# Setup environment
uv sync --extra dev

# Run tests
uv run pytest -v

# Run linting/formatting
uv run pre-commit run --all-files
```

---

## 🤝 Contributing

Contributions are welcome! Whether it's adding a new provider (GitHub, Bitbucket) or a new notifier (Teams, Discord), feel free to open a PR.

1. Fork the repo.
2. Create your feature branch (`git checkout -b feature/amazing-feature`).
3. Commit your changes (`git commit -m 'Add some amazing feature'`).
4. Push to the branch (`git push origin feature/amazing-feature`).
5. Open a Pull Request.

---

## 📄 License
Distributed under the MIT License. See [LICENSE](LICENSE) for more information.
