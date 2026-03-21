# Contributing to git-nudge

First off, thank you for considering contributing to **git-nudge**!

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

```bash
# Install uv (if not already installed)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Setup environment and install dependencies
uv sync --extra dev

# Run the project locally
uv run git-nudge
```

## Modular Architecture

If you want to add a new **Provider** (e.g., GitHub) or **Notifier** (e.g., Discord):
- **Providers**: Implement the `BaseProvider` class in `git_nudge/providers/`.
- **Notifiers**: Implement the `BaseNotifier` class in `git_nudge/notifiers/`.

---
🛡️ Happy coding!
