from pathlib import Path
import pytest

from app.config import Settings
from app.storage.db import RepoDatabase


@pytest.fixture
def tmp_settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data")


@pytest.fixture
def repo_db(tmp_path: Path) -> RepoDatabase:
    db = RepoDatabase(tmp_path / "repo.db")
    db.init_schema()
    return db
