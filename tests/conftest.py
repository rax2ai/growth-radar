import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from storage.database import init_db
from storage.repository import Repository


@pytest.fixture()
def repo(tmp_path):
    conn = init_db(tmp_path / "test.db")
    yield Repository(conn)
    conn.close()
