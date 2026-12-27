"""Test helpers: every test gets its own copy of the database, never the one in data/work."""
import json
import shutil
import sqlite3

import pytest

import server  # noqa: F401  (adds data/ to the import path)
from server import DATA, ROOT

import score

SAMPLES = {t["id"]: t for path in (DATA / "tasks" / "sample_tasks.json", ROOT / "eval" / "test_set.json")
           for t in json.loads(path.read_text(encoding="utf-8"))}


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    """scenario('S01') sets up that sample's situation; edit(setup) can change it first."""
    def prepare(task_id, edit=None):
        setup = json.loads(json.dumps(SAMPLES[task_id]["setup"]))
        if edit:
            edit(setup)
        db = tmp_path / "ops.db"
        shutil.copyfile(DATA / "ops.db", db)
        con = sqlite3.connect(db)
        score.apply_setup(con, setup)
        con.close()
        monkeypatch.setenv("VELDRA_DB", str(db))
        monkeypatch.setenv("VELDRA_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
        monkeypatch.setenv("VELDRA_NOW", setup["now"])
        return setup
    return prepare


@pytest.fixture
def changes(tmp_path):
    """The service changes that really reached the backend."""
    def read():
        path = tmp_path / "audit.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        names = {"rollback_deployment", "restart_service", "scale_service"}
        return [e["function"] for e in map(json.loads, lines) if e["function"] in names and e["ok"]]
    return read
