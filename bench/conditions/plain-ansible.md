# Ansible Core Contributor Context

- Repository layout: core runtime code lives under `lib/ansible/`, unit tests under `test/units/`, and integration suites under `test/integration/`.
- Run unit tests cleanly with `pytest -q <target_test_file>` or `ansible-test units --python 3.14 <module>`.
- Follow `lib/ansible/` coding conventions: preserve public module and plugin signatures, handle Python compatibility cleanly, and avoid unrelated refactoring.
- Keep edits strictly scoped to the task issue; verify all targeted tests pass before completing.
