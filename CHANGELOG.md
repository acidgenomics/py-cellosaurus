# Changelog

## 0.2.2 (2026-12-23)

### Fixes

- Split `synonyms` and `secondary_accession` into separate values again. Since
  0.2.0 each came back as a one-item list holding the whole `"; "`-delimited
  `SY` or `AS` line (for example: `["H358", "H-358", NCIH358"]`), so a lookup by
  a single synonym could fail. Split each item only at a semicolon followed by
  a space so names such as `HER;911` stay intact. Contrary to the 0.2.0 note,
  the parser, not Cellosaurus, stores each line as one list item.

## 0.2.1 (2026-09-01)

### Changes

- Rename the PyPI distribution to `acidgenomics-cellosaurus`. The import name is
  unchanged: `import cellosaurus` still works.
- Publish to PyPI instead of `python.acidgenomics.com`.

## 0.2.0 (2026-07-13)

### Changes

- Handle `list`-typed `secondary_accession` and `synonyms` fields in Cellosaurus
  release 54.0, where these fields changed from `"; "`-delimited strings to lists.

## 0.1.0 (2026-06-19)

### Changes

- Switch license to Apache-2.0.
- Publish to `python.acidgenomics.com` (private PEP 503 index).
- Update installation instructions in README.

---

## 0.0.1 (initial)

Initial release.
