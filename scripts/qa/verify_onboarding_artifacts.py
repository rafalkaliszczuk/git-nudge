#!/usr/bin/env python3
"""Build and exercise GitNudge artifacts from one immutable commit."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import tomllib
import zipfile


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SYNTHETIC_GITLAB_URL = "https://gitlab.example.invalid/api/v4"
SYNTHETIC_WEBHOOK = "https://hooks.slack.invalid/synthetic-webhook"
SYNTHETIC_TOKEN = "SYNTHETIC_GITLAB_TOKEN"
SYNTHETIC_SECRET_MARKERS = (
    SYNTHETIC_TOKEN,
    "SYNTHETIC_WEBHOOK_SECRET",
    "SENSITIVE_RESPONSE_BODY",
)

FAKE_SITE_CUSTOMIZE = r"""import json
import os
import socket
import sys
import types

def block_network(*args, **kwargs):
    print("NETWORK_CONNECT_BLOCKED", file=sys.stderr)
    raise OSError("network disabled by onboarding artifact check")

socket.socket.connect = block_network
socket.socket.connect_ex = block_network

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
    print("FAKE_GET_CALL", file=sys.stderr)
    if url != (
        f"{os.environ['GITLAB_API_URL']}/projects/"
        f"{os.environ['GITLAB_PROJECT_ID']}/merge_requests"
    ):
        raise AssertionError("Unexpected GitLab URL")
    if headers.get("PRIVATE-TOKEN") != os.environ["GITLAB_TOKEN"]:
        raise AssertionError("Unexpected GitLab credential")
    if timeout != (5, 15):
        raise AssertionError("GitLab request lacks finite timeouts")

    mode = os.environ["SMOKE_MODE"]
    if mode == "gitlab-failure":
        return Response(503)
    if mode == "empty" or params["page"] > 1:
        return Response(200, [])
    return Response(
        200,
        [
            {
                "project_id": 4242,
                "iid": 101,
                "title": "Synthetic stale request 101",
                "web_url": "https://gitlab.example.invalid/samples/ledger/-/merge_requests/101",
                "updated_at": "2020-01-03T00:00:00Z",
                "author": {"username": "sample-author"},
                "assignees": [],
            },
            {
                "project_id": 4242,
                "iid": 102,
                "title": "Synthetic recent request 102",
                "web_url": "https://gitlab.example.invalid/samples/ledger/-/merge_requests/102",
                "updated_at": "2999-01-01T00:00:00Z",
                "author": {"username": "sample-author"},
                "assignees": [],
            },
            {
                "project_id": 4242,
                "iid": 103,
                "title": "Synthetic stale request 103",
                "web_url": "https://gitlab.example.invalid/samples/ledger/-/merge_requests/103",
                "updated_at": "2019-01-03T00:00:00Z",
                "author": {"username": "sample-author"},
                "assignees": [],
            },
            {
                "project_id": 4242,
                "iid": 104,
                "title": "Draft: Synthetic request 104",
                "web_url": "https://gitlab.example.invalid/samples/ledger/-/merge_requests/104",
                "updated_at": "2018-01-03T00:00:00Z",
                "draft": True,
                "author": {"username": "sample-author"},
                "assignees": [],
            },
        ],
    )

def fake_post(url, **kwargs):
    print("FAKE_POST_CALL", file=sys.stderr)
    if url != os.environ["SLACK_WEBHOOK_URL"]:
        raise AssertionError("Unexpected Slack webhook")
    if kwargs.get("timeout") != 10:
        raise AssertionError("Slack request lacks a finite timeout")
    payload = kwargs.get("json")
    if not isinstance(payload, dict):
        raise AssertionError("Slack receiver did not receive a JSON object")
    print(
        "FAKE_POST_PAYLOAD=" + json.dumps(payload, sort_keys=True),
        file=sys.stderr,
    )
    return Response(200)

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
def forbidden_dotenv_load():
    if os.environ["SMOKE_MODE"] == "demo":
        raise AssertionError("offline demo attempted to load dotenv")
dotenv.load_dotenv = forbidden_dotenv_load
sys.modules["dotenv"] = dotenv
"""


def run(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {command!r}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result.stdout.strip()


def artifact_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as artifact:
        for chunk in iter(lambda: artifact.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_requirements() -> dict[str, str]:
    versions = {}
    for package in ("setuptools", "wheel"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError as error:
            raise RuntimeError(
                f"The build interpreter must have {package} available; "
                "prepare build dependencies locally and retry without network access."
            ) from error
    setuptools_version = tuple(
        int(part) for part in re.findall(r"\d+", versions["setuptools"])[:2]
    )
    if setuptools_version < (77,):
        raise RuntimeError(
            f"setuptools>=77 is required by this source; found {versions['setuptools']}"
        )
    return versions


def resolve_sha(source_sha: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F]{40}", source_sha):
        raise ValueError("--sha must be a full 40-character commit SHA")
    resolved = run(
        ["git", "rev-parse", "--verify", f"{source_sha}^{{commit}}"],
        cwd=PROJECT_ROOT,
    )
    return resolved.lower()


def make_clean_environment(fake_dir: Path, run_dir: Path, mode: str) -> dict[str, str]:
    return {
        "HOME": str(run_dir),
        "PATH": os.environ.get("PATH", ""),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": str(fake_dir),
        "GITLAB_API_URL": SYNTHETIC_GITLAB_URL,
        "GITLAB_PROJECT_ID": "4242",
        "GITLAB_TOKEN": SYNTHETIC_TOKEN,
        "REQUESTS_DISPLAY_LIMIT": "1",
        "SLACK_WEBHOOK_URL": SYNTHETIC_WEBHOOK,
        "SMOKE_MODE": mode,
        "STALE_THRESHOLD_DAYS": "2",
    }


def make_offline_build_environment(home: Path, python_path: str) -> dict[str, str]:
    environment = {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", ""),
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_NO_CACHE_DIR": "1",
        "PIP_NO_INDEX": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTHONPATH": python_path,
    }
    for name in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR"):
        if name in os.environ:
            environment[name] = os.environ[name]
    return environment


def run_scenario(
    *, cli: Path, fake_dir: Path, run_dir: Path, mode: str, arguments: list[str]
) -> tuple[subprocess.CompletedProcess[str], str]:
    environment = make_clean_environment(fake_dir, run_dir, mode)
    result = subprocess.run(
        [str(cli), *arguments],
        cwd=run_dir,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    output = result.stdout + result.stderr
    if "Traceback" in output or any(
        marker in output for marker in SYNTHETIC_SECRET_MARKERS
    ):
        raise AssertionError(
            f"{mode} output contains a traceback or secret marker:\n{output}"
        )
    if "NETWORK_CONNECT_BLOCKED" in output:
        raise AssertionError(f"{mode} attempted a network connection:\n{output}")
    return result, output


def check_installation(
    artifact: Path,
    *,
    artifact_kind: str,
    artifact_dir: Path,
    fake_dir: Path,
    run_dir: Path,
    build_python: Path,
    build_python_path: str,
    expected_version: str,
) -> dict[str, object]:
    environment_dir = artifact_dir / f"venv-{artifact_kind}"
    run([str(build_python), "-m", "venv", str(environment_dir)], cwd=run_dir)
    scripts = environment_dir / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    cli = scripts / ("git-nudge.exe" if os.name == "nt" else "git-nudge")

    install_env = make_offline_build_environment(run_dir, build_python_path)
    install_args = [
        str(python),
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-cache-dir",
        "--no-deps",
        "--no-index",
        "--ignore-installed",
    ]
    if artifact_kind == "sdist":
        install_args.append("--no-build-isolation")
    install_args.append(str(artifact))
    run(install_args, cwd=run_dir, env=install_env)

    installed_version = run(
        [
            str(python),
            "-c",
            "import importlib.metadata; print(importlib.metadata.version('git-nudge'))",
        ],
        cwd=run_dir,
    )
    if installed_version != expected_version:
        raise AssertionError(
            f"{artifact_kind} installed version {installed_version} != {expected_version}"
        )
    version_result, version_output = run_scenario(
        cli=cli,
        fake_dir=fake_dir,
        run_dir=run_dir,
        mode="metadata",
        arguments=["--version"],
    )
    if version_result.returncode != 0:
        raise AssertionError(f"Installed CLI --version failed:\n{version_output}")
    if expected_version not in version_output:
        raise AssertionError(
            f"Installed CLI reported unexpected version: {version_output}"
        )
    help_result, _ = run_scenario(
        cli=cli,
        fake_dir=fake_dir,
        run_dir=run_dir,
        mode="metadata",
        arguments=["--help"],
    )
    if help_result.returncode != 0:
        raise AssertionError("Installed CLI --help failed")

    demo, demo_output = run_scenario(
        cli=cli, fake_dir=fake_dir, run_dir=run_dir, mode="demo", arguments=["demo"]
    )
    if demo.returncode != 0 or "GitNudge demo" not in demo_output:
        raise AssertionError(f"Offline demo failed for {artifact_kind}:\n{demo_output}")
    if "FAKE_GET_CALL" in demo_output or "FAKE_POST_CALL" in demo_output:
        raise AssertionError(f"Offline demo accessed a fake endpoint:\n{demo_output}")

    preview, preview_output = run_scenario(
        cli=cli,
        fake_dir=fake_dir,
        run_dir=run_dir,
        mode="preview",
        arguments=["scan", "--dry-run"],
    )
    if preview.returncode != 0:
        raise AssertionError(f"Preview failed for {artifact_kind}:\n{preview_output}")
    if "FAKE_POST_CALL" in preview_output:
        raise AssertionError(f"Preview posted to the fake receiver:\n{preview_output}")
    totals_match = re.search(
        r"Totals: scanned=(\d+), included=(\d+), displayed=(\d+), "
        r"skipped_drafts=(\d+), overflow=(\d+), excluded_recent=(\d+)",
        preview_output,
    )
    if not totals_match:
        raise AssertionError(f"Preview totals were not found:\n{preview_output}")
    totals = tuple(int(value) for value in totals_match.groups())
    preview_ids = [
        int(value)
        for value in re.findall(r"Included: project 4242, MR !(\d+)", preview_output)
    ]
    excluded_ids = [
        int(value)
        for value in re.findall(r"Excluded: project 4242, MR !(\d+)", preview_output)
    ]
    if totals != (4, 2, 1, 1, 1, 1) or preview_ids != [103] or excluded_ids != [102]:
        raise AssertionError(
            f"Unexpected preview data: totals={totals}, included={preview_ids}, "
            f"excluded={excluded_ids}"
        )

    delivery, delivery_output = run_scenario(
        cli=cli,
        fake_dir=fake_dir,
        run_dir=run_dir,
        mode="delivery",
        arguments=["scan"],
    )
    if (
        delivery.returncode != 0
        or "Slack notification sent successfully." not in delivery_output
    ):
        raise AssertionError(
            f"Fake delivery failed for {artifact_kind}:\n{delivery_output}"
        )
    post_payloads = re.findall(
        r"^FAKE_POST_PAYLOAD=(.*)$", delivery_output, re.MULTILINE
    )
    if delivery_output.count("FAKE_POST_CALL") != 1 or len(post_payloads) != 1:
        raise AssertionError(f"Delivery did not post exactly once:\n{delivery_output}")
    payload = json.loads(post_payloads[0])
    payload_text = json.dumps(payload, sort_keys=True)
    delivery_ids = [
        int(value) for value in re.findall(r"/merge_requests/(\d+)\|", payload_text)
    ]
    if delivery_ids != preview_ids or totals[1:3] != (2, 1):
        raise AssertionError(
            f"Preview/delivery mismatch: preview={preview_ids}, delivery={delivery_ids}, "
            f"included/displayed={totals[1:3]}"
        )
    if "found 2 stale requests" not in payload_text:
        raise AssertionError(
            f"Delivery payload count differs from preview: {payload_text}"
        )

    empty, empty_output = run_scenario(
        cli=cli,
        fake_dir=fake_dir,
        run_dir=run_dir,
        mode="empty",
        arguments=["scan"],
    )
    if (
        empty.returncode != 0
        or "No stale MRs found. Nothing to notify." not in empty_output
    ):
        raise AssertionError(f"Empty project case failed:\n{empty_output}")
    if "FAKE_POST_CALL" in empty_output or empty_output.count("FAKE_GET_CALL") != 1:
        raise AssertionError(f"Empty project request counts differ:\n{empty_output}")

    failed, failed_output = run_scenario(
        cli=cli,
        fake_dir=fake_dir,
        run_dir=run_dir,
        mode="gitlab-failure",
        arguments=["scan"],
    )
    if (
        failed.returncode != 1
        or "GitLab scan failed during request on page 1 (HTTP 503)."
        not in failed_output
    ):
        raise AssertionError(
            f"Failed GitLab read case did not fail closed:\n{failed_output}"
        )
    if "FAKE_POST_CALL" in failed_output or failed_output.count("FAKE_GET_CALL") != 1:
        raise AssertionError(
            f"Failed GitLab read posted or made unexpected reads:\n{failed_output}"
        )

    return {
        "installed_version": installed_version,
        "demo": "passed; Python socket connect/connect_ex blocked",
        "preview": {
            "totals": totals,
            "included_ids": preview_ids,
            "excluded_ids": excluded_ids,
            "fake_post_calls": 0,
        },
        "delivery": {"included_ids": delivery_ids, "fake_post_calls": 1},
        "empty_project": {
            "exit_code": empty.returncode,
            "fake_get_calls": 1,
            "fake_post_calls": 0,
        },
        "gitlab_http_503": {
            "exit_code": failed.returncode,
            "fake_get_calls": 1,
            "fake_post_calls": 0,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha", required=True, help="full commit SHA to build from")
    parser.add_argument(
        "--keep-artifacts",
        action="store_true",
        help="retain the temporary source, distributions, and installed environments",
    )
    args = parser.parse_args()

    try:
        source_sha = resolve_sha(args.sha)
        build_versions = build_requirements()
    except (RuntimeError, ValueError) as error:
        parser.error(str(error))
    temp_root = Path(tempfile.mkdtemp(prefix="git-nudge-onboarding-")).resolve()
    keep_artifacts = args.keep_artifacts
    try:
        if temp_root.is_relative_to(PROJECT_ROOT.resolve()):
            raise RuntimeError(
                "Temporary artifact directory must be outside the source tree"
            )

        source_dir = temp_root / "source"
        source_dir.mkdir()
        archive = subprocess.run(
            ["git", "archive", "--format=tar", source_sha],
            cwd=PROJECT_ROOT,
            capture_output=True,
            check=True,
        ).stdout
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as source_tar:
            source_tar.extractall(source_dir)

        with (source_dir / "pyproject.toml").open("rb") as pyproject:
            metadata = tomllib.load(pyproject)
        expected_version = metadata["project"]["version"]
        source_date_epoch = run(
            ["git", "show", "-s", "--format=%ct", source_sha], cwd=PROJECT_ROOT
        )

        artifacts_dir = temp_root / "artifacts"
        artifacts_dir.mkdir()
        build_python = Path(sys.executable).resolve()
        build_python_path = os.pathsep.join(
            value
            for value in (
                sysconfig.get_paths()["purelib"],
                os.environ.get("PYTHONPATH", ""),
            )
            if value
        )
        build_env = make_offline_build_environment(temp_root, build_python_path)
        build_env["SOURCE_DATE_EPOCH"] = source_date_epoch
        run(
            [
                str(build_python),
                "-m",
                "pip",
                "wheel",
                "--disable-pip-version-check",
                "--no-index",
                "--no-deps",
                "--no-build-isolation",
                "--wheel-dir",
                str(artifacts_dir),
                str(source_dir),
            ],
            cwd=temp_root,
            env=build_env,
        )
        sdist_name = run(
            [
                str(build_python),
                "-c",
                "import sys; from setuptools.build_meta import build_sdist; "
                "print(build_sdist(sys.argv[1]))",
                str(artifacts_dir),
            ],
            cwd=source_dir,
            env=build_env,
        ).splitlines()[-1]
        wheel_path = next(artifacts_dir.glob("git_nudge-*.whl"))
        sdist_path = artifacts_dir / sdist_name
        if not sdist_path.is_file():
            raise AssertionError(
                f"Setuptools did not create the expected sdist: {sdist_path}"
            )
        with zipfile.ZipFile(wheel_path) as wheel:
            if not any(
                name.endswith("/LICENSE") or name.endswith("/licenses/LICENSE")
                for name in wheel.namelist()
            ):
                raise AssertionError("Wheel does not contain LICENSE")
        with tarfile.open(sdist_path, "r:gz") as sdist:
            if not any(name.endswith("/LICENSE") for name in sdist.getnames()):
                raise AssertionError("Sdist does not contain LICENSE")

        fake_dir = temp_root / "fake-modules"
        fake_dir.mkdir()
        (fake_dir / "sitecustomize.py").write_text(
            FAKE_SITE_CUSTOMIZE, encoding="utf-8"
        )
        run_dir = temp_root / "outside-source-tree"
        run_dir.mkdir()
        if run_dir.is_relative_to(source_dir):
            raise RuntimeError(
                "Installed scenarios must run outside the exported source"
            )

        results = {}
        for kind, artifact in (("wheel", wheel_path), ("sdist", sdist_path)):
            results[kind] = {
                "filename": artifact.name,
                "sha256": artifact_sha256(artifact),
                "scenarios": check_installation(
                    artifact,
                    artifact_kind=kind,
                    artifact_dir=temp_root,
                    fake_dir=fake_dir,
                    run_dir=run_dir,
                    build_python=build_python,
                    build_python_path=build_python_path,
                    expected_version=expected_version,
                ),
            }

        report = {
            "source_sha": source_sha,
            "source_version": expected_version,
            "source_date_epoch": int(source_date_epoch),
            "build_tools": build_versions,
            "network_policy": "Artifact build/install uses no package index; the demo harness blocks Python socket connect/connect_ex; all scan calls are synthetic fakes; use Docker --network none for a full network-isolated container check.",
            "artifacts": results,
            "schedule_upgrade_notes": [
                "Record the existing schedule's immutable image digest or package version before an upgrade; do not use mutable latest as the rollback reference.",
                "After a delivery rejection or timeout, inspect channel history and scheduler attempts before retrying; GitNudge has no idempotency ledger, so a scheduler retry may duplicate a message.",
            ],
            "limitations": [
                "Docker demo with --network none is checked separately from this Python artifact harness.",
                "GitHub Actions status is recorded separately from this local artifact run.",
            ],
        }
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    finally:
        if keep_artifacts:
            print(f"Artifacts retained at: {temp_root}", file=sys.stderr)
        else:
            shutil.rmtree(temp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
