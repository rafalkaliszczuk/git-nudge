# Release candidate validation for operators

Use this procedure to validate one immutable GitNudge revision before changing a scheduled deployment. It does not publish an artifact or change a schedule. Run it in a clean checkout with synthetic data only; never use a real Slack webhook for the smoke cases.

## 1. Pin the candidate and inspect CI

Record the full candidate commit SHA from the proposed release. Confirm that the checkout is clean before switching revisions:

```bash
git status --short
test -z "$(git status --porcelain)"
git fetch origin
CANDIDATE_SHA="replace-with-full-40-character-commit-sha"
git cat-file -e "$CANDIDATE_SHA^{commit}"
git checkout --detach "$CANDIDATE_SHA"
test "$(git rev-parse HEAD)" = "$CANDIDATE_SHA"
test -z "$(git status --porcelain)"
git merge-base --is-ancestor origin/main "$CANDIDATE_SHA"
git show -s --format='%H %s' "$CANDIDATE_SHA"
```

List workflow runs for that exact SHA and open each required run. Record its full SHA, conclusion, URL, and job results; a run for a different SHA, a skipped required job, or a failed job does not validate this candidate.

```bash
gh run list -R rafalkaliszczuk/git-nudge --commit "$CANDIDATE_SHA" \
  --json databaseId,name,headSha,status,conclusion,url
RUN_ID="replace-with-the-run-id"
gh run view "$RUN_ID" -R rafalkaliszczuk/git-nudge \
  --json databaseId,name,headSha,status,conclusion,url,jobs
```

For a pull request, require successful `test`, `pre-commit`, and `distribution` checks. `distribution` builds a local image without registry access and exercises its entry point. The `build-and-push` job is intentionally skipped on pull requests; the normal push to `main` runs it and updates the mutable `latest` image. Record that post-merge run separately against the merge SHA from the PR, then read the digest from the `build-and-push` job log:

```bash
MAIN_SHA="replace-with-full-40-character-merge-sha"
gh run list -R rafalkaliszczuk/git-nudge --commit "$MAIN_SHA" \
  --json databaseId,name,headSha,status,conclusion,url
RUN_ID="replace-with-the-main-push-run-id"
test "$(gh run view "$RUN_ID" -R rafalkaliszczuk/git-nudge \
  --json headSha --jq .headSha)" = "$MAIN_SHA"
gh run view "$RUN_ID" -R rafalkaliszczuk/git-nudge \
  --json headSha,status,conclusion,jobs
PUSH_JOB_ID="$(gh run view "$RUN_ID" -R rafalkaliszczuk/git-nudge \
  --json jobs --jq '.jobs[] | select(.name == "build-and-push") | .databaseId')"
gh run view "$RUN_ID" -R rafalkaliszczuk/git-nudge \
  --job "$PUSH_JOB_ID" --log \
  | rg -o '"containerimage\.digest": "sha256:[0-9a-f]{64}"'
```

Confirm the workflow and `build-and-push` job succeeded for exactly `MAIN_SHA`; retain the full digest line with the run URL. Do not start a tag workflow for this check.

## 2. Run source checks and build both Python artifacts

Use the repository's development environment for tests and hooks. Build the actual wheel and source distribution from the pinned revision, validate package metadata, and keep the artifacts local:

```bash
uv sync --extra dev
uv run pytest -q tests/test_installed_distribution.py \
  tests/test_gitlab_scan_failure.py tests/test_slack_notifier.py tests/test_main.py
uv run pytest -q
uv run pre-commit run --all-files
git diff --check

uv pip install --python .venv/bin/python build twine
.venv/bin/python -m build --sdist --wheel --outdir dist
.venv/bin/python -m twine check dist/*
shasum -a 256 dist/*
tar -tzf dist/git_nudge-*.tar.gz | sort
unzip -l dist/git_nudge-*.whl
```

Confirm that the sdist and wheel both contain the package and license. Save each exact filename and SHA-256. The `tests/test_installed_distribution.py` cases build a wheel from a temporary source copy, install it into a temporary virtual environment outside the checkout, and exercise success, empty results, failed GitLab reads, HTTP rejection, uncertain timeout, and invalid CLI arguments with synthetic HTTP fakes. The other targeted tests cover the corresponding source-level error handling. The clean-install step below separately checks the actual wheel and sdist emitted into `dist/`.

## 3. Clean-install the built wheel and sdist

Create a separate environment for each artifact and run it outside the repository. Replace the artifact placeholders with the filenames reported above:

```bash
VERIFY_DIR="$(mktemp -d)"
uv run --python 3.11 python -m venv "$VERIFY_DIR/wheel-venv"
"$VERIFY_DIR/wheel-venv/bin/python" -m pip install --no-cache-dir \
  "$PWD/dist/<wheel-filename>.whl"
(
  cd "$VERIFY_DIR"
  "$VERIFY_DIR/wheel-venv/bin/git-nudge" --help
  "$VERIFY_DIR/wheel-venv/bin/git-nudge" --version
  "$VERIFY_DIR/wheel-venv/bin/python" -c \
    'from importlib.metadata import version; print(version("git-nudge"))'
)

uv run --python 3.11 python -m venv "$VERIFY_DIR/sdist-venv"
"$VERIFY_DIR/sdist-venv/bin/python" -m pip install --no-cache-dir \
  "$PWD/dist/<sdist-filename>.tar.gz"
(
  cd "$VERIFY_DIR"
  "$VERIFY_DIR/sdist-venv/bin/git-nudge" --help
  "$VERIFY_DIR/sdist-venv/bin/git-nudge" --version
  "$VERIFY_DIR/sdist-venv/bin/python" -c \
    'from importlib.metadata import version; print(version("git-nudge"))'
)
```

The printed package version must match the pinned candidate's `pyproject.toml`; do not infer it from an issue milestone or a planned release name. Also check process status directly: `--help` and `--version` return `0`, a malformed option returns `2`, and a run with required variables removed returns `1` before making a request. Run only from the temporary directory without a `.env` file. Docker itself reserves `125`, `126`, and `127` for container invocation errors, so distinguish those from an application exit status.

## 4. Build and smoke-test the local Docker image

Build an unpushed image for the architecture being checked. The current CI has no platform matrix and its Ubuntu runner builds `linux/amd64`; record that as the CI-verified architecture. No `linux/arm64` support claim follows from that job. These commands use Docker's `default` context and Buildx builder; replace both consistently if the intended local engine uses another context.

```bash
IMAGE_TAG="git-nudge:verify-$CANDIDATE_SHA"
docker --context default buildx build --builder default --platform linux/amd64 \
  --load --tag "$IMAGE_TAG" .
docker --context default image inspect "$IMAGE_TAG" \
  --format '{{.Id}} {{.Os}}/{{.Architecture}}'
docker --context default run --platform linux/amd64 --rm "$IMAGE_TAG" --help
docker --context default run --platform linux/amd64 --rm "$IMAGE_TAG" --version
docker --context default run --platform linux/amd64 --rm --entrypoint sh "$IMAGE_TAG" \
  -c 'test -f /app/LICENSE'
```

The local image ID and inspected platform identify this unpushed build. CI's `distribution` check also verifies the image entry point and the presence of `/app/LICENSE`. The package version printed by the installed command is the image's embedded metadata version.

## 5. Interpret outcomes and scheduler retries

| Observed outcome | Application status | Expected requests and operator action |
| --- | ---: | --- |
| `--help` or `--version` | `0` | No API request. |
| Completed scan with no stale merge requests | `0` | GitLab reads complete; no Slack POST is sent. |
| Completed scan and Slack returns 2xx | `0` | One Slack POST was accepted. |
| GitLab read, response, JSON, or record failure | `1` | The scan fails before Slack delivery; no partial report is sent. Inspect the sanitized error and GitLab availability/configuration. |
| Slack returns non-2xx | `1` | The attempt reports an HTTP rejection. Inspect channel history and the response status before retrying; a non-zero status is not a general idempotency guarantee. |
| Slack timeout | `1` | Delivery outcome is unknown. A single process makes one POST and does not retry it internally. Check Slack history and the scheduler attempt before any manual retry. |
| Other Slack transport failure | `1` | The client reports a transport error; whether Slack accepted the request may be unknown. Inspect history and attempt records first. |
| Invalid command-line option | `2` | Fix the command before running the schedule. |

GitNudge has no idempotency key or durable send ledger. If Slack accepts a POST but its response is lost, the process can exit `1`; a scheduler retry may then send a duplicate. Do not promise exactly-once delivery. Review both channel history and scheduler attempts before retrying an uncertain run. One process making at most one POST does not prevent duplicates across process retries.

## 6. Record release notes and rollback inputs

Check every release-note statement against the tests and installed artifacts for the exact SHA. Record the candidate SHA and metadata version, CI URLs and conclusions, wheel/sdist filenames and checksums, clean-install outcomes, local image ID/platform, and the post-merge image digest. State only architectures actually built and tested.

Before a later schedule change, record its current immutable image digest or package version and its reference. On a failure or uncertain delivery, pause retries and inspect channel history and scheduler attempts. Restore the recorded known-good digest or version through the normal deployment procedure, confirm the schedule points to it and has no overlapping retry, then resume according to the operator's change process. A rollback cannot retract a Slack message or prove whether an uncertain POST succeeded. Do not record `latest` as the rollback artifact.

## Candidate version note

The repository metadata currently reports `1.0.0`; the `v1.0.1` issue milestone is a release goal, not evidence that the checked-out artifacts are version `1.0.1`. This task does not change package metadata, create a tag, publish a release or publish a package. Report the observed metadata version alongside the candidate SHA.
