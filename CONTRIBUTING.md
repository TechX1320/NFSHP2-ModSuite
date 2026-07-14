# Contributing

Contributions are welcome when they preserve the project's guarded, evidence-based approach.

## Ground rules

- Do not include game files, executable dumps, ISOs, BIOS files, extracted copyrighted assets, or proprietary SDK material.
- Keep all Python modules in `scripts/`; `main.py` is the only allowed root-level Python file.
- Add focused tests for behavior changes.
- Keep confirmed, experimental, and research-only behavior clearly separated.
- Do not change SLUS offsets or patch bytes without reproducible evidence, original-byte validation, and restoration tests.
- Preserve transactional writes and clean backups.

## Development setup

```bat
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
```

## Pull requests

Explain the problem, the scope, tests run, and any remaining runtime validation. A passing synthetic/unit test is not the same as in-game PCSX2 confirmation; label it honestly.
## Optional proprietary test fixtures

Game-derived fixtures are not included. To run fixture-dependent tests, place your legally obtained test files in a private directory and set `NFSHP2_TEST_FIXTURES` to that directory before running pytest. Tests skip safely when the variable or required files are absent. Never commit those files.

