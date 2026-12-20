"""Shared pytest fixtures using isolated temporary SQLite databases and media directories."""

from collections.abc import Callable
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.main import create_app


@pytest.fixture(autouse=True)
def no_ambient_aws_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee tests never use real AWS credentials, profiles or the metadata service."""
    for name in (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_PROFILE",
        "AWS_DEFAULT_PROFILE",
        "AWS_SHARED_CREDENTIALS_FILE",
        "AWS_CONFIG_FILE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", os.devnull)
    monkeypatch.setenv("AWS_CONFIG_FILE", os.devnull)


@pytest.fixture
def make_settings(tmp_path: Path) -> Callable[..., Settings]:
    """Factory creating isolated Settings backed by tmp_path SQLite and media dirs."""

    def _factory(**overrides: object) -> Settings:
        db_file = (tmp_path / "test_andaaz_se.db").as_posix()
        media_dir = (tmp_path / "media").as_posix()
        defaults: dict[str, object] = {
            "APP_ENV": "test",
            "DATABASE_URL": f"sqlite:///{db_file}",
            "MEDIA_DIR": media_dir,
            "MAX_VIDEO_MB": 2,
            "PIPELINE_MODE": "mock",
            "CORS_ORIGINS": ["http://localhost:3000"],
        }
        defaults.update(overrides)
        return Settings(_env_file=None, **defaults)  # type: ignore[arg-type]

    return _factory


@pytest.fixture
def test_app(make_settings: Callable[..., Settings]) -> FastAPI:
    """Isolated FastAPI app configured with temporary SQLite DB and media storage."""
    return create_app(make_settings())


@pytest.fixture
def test_client(test_app: FastAPI) -> TestClient:
    """TestClient bound to the isolated FastAPI test application."""
    return TestClient(test_app)
