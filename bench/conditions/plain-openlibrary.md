# OpenLibrary Contributor Context

- Repository layout: core application modules live under `openlibrary/` and `infogami/`, and test suites under `openlibrary/tests/` and `tests/`.
- Run targeted tests cleanly with `pytest -q <target_test_file>` before finishing.
- Preserve existing API contracts, database schema helpers, and template interfaces; keep fixes focused on the issue root cause.
- Avoid modifying unrelated services, translation catalogs, or configuration files outside task scope.
