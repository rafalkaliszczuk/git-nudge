import os
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap
import zipfile

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def installed_distribution(tmp_path_factory):
    work_directory = tmp_path_factory.mktemp("installed-distribution")
    source_directory = work_directory / "source"
    source_directory.mkdir()

    for filename in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy2(PROJECT_ROOT / filename, source_directory / filename)
    shutil.copytree(PROJECT_ROOT / "git_nudge", source_directory / "git_nudge")

    wheel_directory = work_directory / "wheels"
    wheel_directory.mkdir()
    if importlib.util.find_spec("pip") is None:
        subprocess.run(
            [sys.executable, "-m", "ensurepip", "--upgrade"],
            check=True,
            capture_output=True,
            text=True,
        )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--disable-pip-version-check",
            "--no-build-isolation",
            "--no-deps",
            "--wheel-dir",
            str(wheel_directory),
            str(source_directory),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    wheel_path = next(wheel_directory.glob("git_nudge-*.whl"))
    with zipfile.ZipFile(wheel_path) as wheel:
        assert any(
            name.endswith(".dist-info/licenses/LICENSE") for name in wheel.namelist()
        )

    environment_directory = work_directory / "venv"
    subprocess.run(
        [sys.executable, "-m", "venv", str(environment_directory)],
        check=True,
        capture_output=True,
        text=True,
    )
    scripts_directory = environment_directory / (
        "Scripts" if os.name == "nt" else "bin"
    )
    python = scripts_directory / ("python.exe" if os.name == "nt" else "python")
    cli = scripts_directory / ("git-nudge.exe" if os.name == "nt" else "git-nudge")
    subprocess.run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-deps",
            "--no-index",
            str(wheel_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    return cli, work_directory


@pytest.mark.parametrize(
    ("mode", "arguments", "return_code", "get_count", "post_count", "message"),
    [
        (
            "demo",
            ["demo"],
            0,
            0,
            0,
            "GitNudge demo",
        ),
        (
            "empty",
            [],
            0,
            1,
            0,
            "No stale MRs found. Nothing to notify.",
        ),
        (
            "delivered",
            [],
            0,
            2,
            1,
            "Slack notification sent successfully.",
        ),
        (
            "dry-run",
            ["--dry-run"],
            0,
            2,
            0,
            "Totals: scanned=1, included=1, displayed=1, skipped_drafts=0, "
            "overflow=0, excluded_recent=0",
        ),
        (
            "dry-run-no-webhook",
            ["scan", "--dry-run"],
            0,
            2,
            0,
            "Totals: scanned=1, included=1, displayed=1, skipped_drafts=0, "
            "overflow=0, excluded_recent=0",
        ),
        (
            "dry-run-empty",
            ["--dry-run"],
            0,
            1,
            0,
            "Totals: scanned=0, included=0, displayed=0, skipped_drafts=0, "
            "overflow=0, excluded_recent=0",
        ),
        (
            "dry-run-failed",
            ["scan", "--dry-run"],
            1,
            1,
            0,
            "GitLab scan failed during request on page 1 (HTTP 503).",
        ),
        (
            "incomplete",
            [],
            1,
            1,
            0,
            "GitLab scan failed during request on page 1 (HTTP 503).",
        ),
        (
            "rejected",
            [],
            1,
            2,
            1,
            "Slack delivery failed (HTTP status 403).",
        ),
        (
            "uncertain",
            [],
            1,
            2,
            1,
            "Slack delivery outcome unknown (request timed out).",
        ),
        (
            "invalid-invocation",
            ["--unknown"],
            2,
            0,
            0,
            "unrecognized arguments: --unknown",
        ),
    ],
)
def test_installed_cli_smoke_cases(
    tmp_path,
    installed_distribution,
    mode,
    arguments,
    return_code,
    get_count,
    post_count,
    message,
):
    cli, work_directory = installed_distribution
    fake_directory = tmp_path / "fakes"
    fake_directory.mkdir()
    (fake_directory / "sitecustomize.py").write_text(
        textwrap.dedent(
            """
            import os
            import sys
            import types

            class RequestException(Exception):
                pass

            class Timeout(RequestException):
                pass

            class ConnectTimeout(Timeout):
                pass

            class ReadTimeout(Timeout):
                pass

            class Response:
                def __init__(self, status_code, payload=None):
                    self.status_code = status_code
                    self.text = "SENSITIVE_RESPONSE_BODY"
                    self._payload = payload

                def json(self):
                    return self._payload

            def fake_get(url, headers, params, timeout):
                print("SMOKE_GET_CALL", file=sys.stderr)
                expected_url = (
                    f"{os.environ['GITLAB_API_URL']}/projects/"
                    f"{os.environ['GITLAB_PROJECT_ID']}/merge_requests"
                )
                if url != expected_url:
                    raise AssertionError("Unexpected GitLab URL")
                if headers.get("PRIVATE-TOKEN") != os.environ["GITLAB_TOKEN"]:
                    raise AssertionError("Unexpected GitLab credential")
                if timeout != (5, 15):
                    raise AssertionError("GitLab request lacks finite timeouts")

                mode = os.environ["SMOKE_MODE"]
                if mode in {"incomplete", "dry-run-failed"}:
                    return Response(503)
                if mode in {"delivered", "rejected", "uncertain", "dry-run", "dry-run-no-webhook"} and params[
                    "page"
                ] == 1:
                    return Response(
                        200,
                        [{
                            "project_id": 12345,
                            "iid": 1,
                            "title": "Synthetic stale request",
                            "web_url": "https://gitlab.example.invalid/project/-/merge_requests/1",
                            "updated_at": "2020-01-01T00:00:00Z",
                            "author": {"username": "synthetic-user"},
                            "assignees": [],
                        }],
                    )
                return Response(200, [])

            def fake_post(url, **kwargs):
                print("SMOKE_POST_CALL", file=sys.stderr)
                if url != os.environ["SLACK_WEBHOOK_URL"]:
                    raise AssertionError("Unexpected Slack webhook")
                if kwargs.get("timeout") != 10:
                    raise AssertionError("Slack request lacks a finite timeout")
                if os.environ["SMOKE_MODE"] == "uncertain":
                    raise ReadTimeout("SENSITIVE_RESPONSE_BODY")
                status_code = 403 if os.environ["SMOKE_MODE"] == "rejected" else 200
                return Response(status_code)

            requests = types.ModuleType("requests")
            requests.exceptions = types.SimpleNamespace(
                RequestException=RequestException,
                Timeout=Timeout,
                ConnectTimeout=ConnectTimeout,
                ReadTimeout=ReadTimeout,
            )
            requests.get = fake_get
            requests.post = fake_post
            sys.modules["requests"] = requests

            dotenv = types.ModuleType("dotenv")
            dotenv.load_dotenv = lambda: None
            sys.modules["dotenv"] = dotenv
            """
        )
    )

    working_directory = tmp_path / "outside-checkout"
    working_directory.mkdir()
    environment = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONNOUSERSITE": "1",
        "PYTHONPATH": str(fake_directory),
        "SMOKE_MODE": mode,
        "GITLAB_TOKEN": "SYNTHETIC_GITLAB_TOKEN",
        "GITLAB_PROJECT_ID": "12345",
        "GITLAB_API_URL": "https://gitlab.example.invalid/api/v4",
    }
    if mode != "dry-run-no-webhook" and mode != "dry-run-failed":
        environment["SLACK_WEBHOOK_URL"] = (
            "https://hooks.slack.invalid/SYNTHETIC_WEBHOOK_SECRET"
        )
    result = subprocess.run(
        [str(cli), *arguments],
        cwd=working_directory,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    output = result.stdout + result.stderr
    assert result.returncode == return_code
    assert message in output
    assert result.stderr.count("SMOKE_GET_CALL") == get_count
    assert result.stderr.count("SMOKE_POST_CALL") == post_count
    assert "Traceback" not in output
    for sensitive_value in (
        "SYNTHETIC_GITLAB_TOKEN",
        "SYNTHETIC_WEBHOOK_SECRET",
        "SENSITIVE_RESPONSE_BODY",
    ):
        assert sensitive_value not in output
    assert PROJECT_ROOT not in working_directory.parents
    assert work_directory in cli.parents
