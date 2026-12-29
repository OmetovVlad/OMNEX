from contextlib import closing
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.bootstrap import build_container
from app.core.config import load_config
from app.main import create_app


@pytest.fixture
def client(tmp_path):
    cfg = replace(load_config(), data_dir=tmp_path / "data", project_roots=(str(tmp_path / "projects"),))
    state = build_container(cfg)
    token = auth.make_token(cfg.secret_key, cfg.auth_user, 3600)
    # Entering TestClient directly would start background schedulers and CLI probes.
    with closing(TestClient(create_app(state), headers={"authorization": "Bearer " + token})) as http:
        yield http


@pytest.fixture
def state(client):
    return client.app.state.container


@pytest.fixture
def project_dir(tmp_path):
    root = tmp_path / "projects"
    root.mkdir()
    return root
