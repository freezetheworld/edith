# EDITH vs DeepSeek Harness

Same model, same tasks, disposable workspaces, each harness on its defaults. Tasks and checklists were committed before the first run.

    backend/.venv/bin/python benchmark/run.py --runs 1           # pilot
    backend/.venv/bin/python benchmark/report.py results/<file>

EDITH runs as an isolated server: its own database (`sanctuary_bench`), HOME, vault and workspace root, so the live app and its providers are never involved. DeepSeek Harness runs with session-log upload switched off (`dsh-no-upload.yml`) and an isolated `DSH_HOME`. The key is read from `~/Desktop/github_clones/dsh-sandbox/.env` and never written anywhere.

**What this does not cover:** EDITH's browser, devices and panels have no equivalent. Tasks are small, local and few, so treat differences as indications.
