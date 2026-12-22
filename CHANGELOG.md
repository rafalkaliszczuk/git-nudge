# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Added `scan --dry-run` and `--dry-run` previews that show GitLab scan selection without posting to Slack.

### Changed
- Added an operator guide for validating pinned release candidates, interpreting CLI and delivery outcomes, handling scheduler retry risks, and preparing rollback.

## [1.0.0] - 2026-03-21

### Added
- Initial release of **git-nudge**.
- GitLab Provider for fetching stale Merge Requests.
- Slack Notifier for sending formatted reminders via Webhooks.
- Docker Support with official image (`rkali77/git-nudge`).
- CI/CD automation via GitHub Actions.
- Comprehensive unit tests with API mocking.
- Professional documentation and contribution guidelines.

[unreleased]: https://github.com/rafalkaliszczuk/git-nudge/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/rafalkaliszczuk/git-nudge/releases/tag/v1.0.0
