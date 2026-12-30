# Local Agent Instructions

This repository follows **Universal Lean Agentic Testing & TDD v2.0**.

- Active profile: `.agents/testing-profile.yaml` (matches `.github/workflows/docker-build.yml` coverage floor `>=35%`).
- Docs-only changes run `T0 / L0` checks (`git diff --check`, `scripts/check_docs_version.py`).
- Code changes use focused `pytest` runs during iteration (`T1–T4`), and full `ruff`, `bandit`, and `pytest --cov=app --cov-fail-under=35` before PR/release.
