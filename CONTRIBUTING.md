# Contributing to git-nudge

First off, thank you for considering contributing to **git-nudge**!

## Offline first-run check

After installing the development dependencies, run the focused onboarding check:

```bash
python -m pytest -q \
  tests/test_demo.py \
  tests/test_cli_options.py \
  tests/test_dry_run.py \
  tests/test_installed_distribution.py \
  tests/test_package_metadata.py
```

These tests use bundled synthetic merge requests and local HTTP fakes. The installed-distribution test builds a wheel from a temporary source copy, installs it into a fresh environment outside the checkout without using an index, and exercises the installed CLI from that clean directory. No GitLab token, Slack webhook, live workspace, or network request is needed. The test command itself remains offline when the development dependencies have already been installed.

## How Can I Contribute?

### Reporting Bugs
- Check the [Issues](https://github.com/rafalkaliszczuk/git-nudge/issues) to see if the bug has already been reported.
- If not, open a new issue. Clearly describe the problem and include steps to reproduce it.

### Suggesting Enhancements
- Open a new issue with a clear title and description of the proposed feature.

### Pull Requests
1. Fork the repository.
2. Create a new branch for your feature or bugfix: `git checkout -b feature/your-feature-name`.
3. Install development dependencies: `uv sync --extra dev`.
4. Make your changes and add tests if applicable.
5. Run the test suite: `uv run pytest`.
6. Ensure your code follows the project style: `uv run pre-commit run --all-files`.
7. Commit your changes and push to your fork.
8. Open a Pull Request against the `main` branch.

## Development Setup

We use [uv](https://github.com/astral-sh/uv) for dependency management.

### Distribution and CI checks

Pull requests run the test suite on Python 3.11 and 3.14, run all pre-commit hooks, and build the Docker image without logging in to or writing to a registry. The tests build a wheel, install it into a fresh environment outside the checkout, and exercise the installed CLI with local HTTP fakes. The Docker job checks the image entry point and verifies that the license is present.

Run the same checks locally with:

```bash
uv venv --python 3.11 env/py311
uv pip install --python env/py311 ".[dev]"
env/py311/bin/python -m pytest

uv venv --python 3.14 env/py314
uv pip install --python env/py314 ".[dev]"
env/py314/bin/python -m pytest

env/py311/bin/pre-commit run --all-files
docker build --tag git-nudge:local .
docker run --rm git-nudge:local --help
docker run --rm git-nudge:local --version
docker run --rm --entrypoint sh git-nudge:local -c 'test -f /app/LICENSE'
```

On Windows, use the `Scripts/python.exe` and `Scripts/pre-commit.exe` paths inside each environment.

```bash
# Install uv (if not already installed)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Setup environment and install dependencies
uv sync --extra dev

# Run the project locally
uv run git-nudge
```

## Modular Architecture

If you want to add a provider or notifier:
- **Providers**: Implement the `BaseProvider` class in `git_nudge/providers/`.
- **Notifiers**: Implement the `BaseNotifier` class in `git_nudge/notifiers/`.

---
🛡️ Happy coding!
