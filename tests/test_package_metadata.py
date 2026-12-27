from pathlib import Path
import tomllib


def test_package_summary_matches_current_gitlab_and_slack_support():
    project_root = Path(__file__).resolve().parents[1]
    project_metadata = tomllib.loads((project_root / "pyproject.toml").read_text())[
        "project"
    ]
    summary = project_metadata["description"].lower()
    keywords = {keyword.lower() for keyword in project_metadata["keywords"]}
    listing_copy = (project_root / "docs/listing-copy.md").read_text()
    readme = (project_root / "README.md").read_text()

    assert "gitlab" in summary
    assert "slack" in summary
    assert "github" not in summary
    assert {"gitlab", "slack"}.issubset(keywords)
    assert f"## Short description\n\n{project_metadata['description']}" in listing_copy
    assert (
        "GitHub pull request scanning and other providers are not implemented."
        in readme
    )
