# Contributing to VDM

Thank you for contributing to **VDM**! Every line of code, documentation, and artwork in this project is original and open-source under the MIT License.

## Guidelines

1. **Original work only:** Do not copy code, text, icons, or branding from commercial download managers.
2. **Code style:** Python 3.11+ with type annotations, concise docstrings, modular files, and zero blocking I/O on the PySide6 GUI thread.
3. **Dependencies:** Only 100% free and open-source libraries are allowed.

## Setting Up Locally

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

## Running Tests

```powershell
python -m unittest discover -s vdm/tests -v
```

When running GUI tests in headless CI environments, set `QT_QPA_PLATFORM=offscreen`.

## Pull Requests

- Keep PRs focused and include unit or integration tests for new engine, server, media, or UI behavior.
- Update `CHANGELOG.md` under `[Unreleased]` if adding user-facing features or fixes.
