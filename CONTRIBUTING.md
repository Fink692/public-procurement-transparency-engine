# Contributing

Thanks for helping make public procurement easier to inspect.

## Before you begin

- Keep findings explainable, sourced, and appropriate for human review.
- Do not add language that asserts corruption, fraud, or wrongdoing from a risk signal alone.
- Preserve publisher boundaries and provenance when changing ingestion or identity logic.

## Local workflow

```sh
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
```

Create a focused branch, add regression tests for behavior changes, and open a draft pull request early. Describe the source data shape, expected evidence, and any false-positive trade-offs for new rules.

## Pull request checklist

- [ ] Tests pass locally.
- [ ] New or changed finding rules include a benign non-trigger case.
- [ ] Evidence includes concrete source records or relationship references.
- [ ] Public API or migration changes are documented.
- [ ] The wording presents findings as review leads, not conclusions.
