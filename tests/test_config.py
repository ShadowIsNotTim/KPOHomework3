from __future__ import annotations

from analysis.app.config import load_config as load_analysis_config
from file_service.app.config import load_config as load_file_config
from gateway.app.config import load_config as load_gateway_config


def test_file_config_reads_explicit_env_values():
    config = load_file_config(
        {
            "DATABASE_URL": "sqlite://",
            "MAX_UPLOAD_MB": "3",
            "S3_BUCKET": "custom-bucket",
            "INTERNAL_TOKEN": "secret",
        }
    )
    assert config["DATABASE_URL"] == "sqlite://"
    assert config["MAX_UPLOAD_MB"] == 3
    assert config["MAX_CONTENT_LENGTH"] == 5 * 1024 * 1024
    assert config["S3_BUCKET"] == "custom-bucket"
    assert config["INTERNAL_TOKEN"] == "secret"


def test_analysis_config_reads_explicit_env_values():
    config = load_analysis_config(
        {
            "MAX_UPLOAD_MB": "4",
            "DOWNLOAD_READ_TIMEOUT": "12",
            "MAX_COMPRESSION_RATIO": "50",
        }
    )
    assert config["MAX_UPLOAD_MB"] == 4
    assert config["DOWNLOAD_READ_TIMEOUT"] == 12
    assert config["MAX_COMPRESSION_RATIO"] == 50


def test_gateway_config_reads_explicit_env_values():
    config = load_gateway_config(
        {
            "MAX_UPLOAD_MB": "2",
            "ASSIGNMENT_PAGE_SIZE": "5",
            "SESSION_COOKIE_SECURE": "true",
            "DEMO_SEED": "1",
            "BOOTSTRAP_ADMIN_LOGIN": "root",
        }
    )
    assert config["MAX_UPLOAD_MB"] == 2
    assert config["MAX_CONTENT_LENGTH"] == 4 * 1024 * 1024
    assert config["ASSIGNMENT_PAGE_SIZE"] == 5
    assert config["SESSION_COOKIE_SECURE"] is True
    assert config["DEMO_SEED"] is True
    assert config["BOOTSTRAP_ADMIN_LOGIN"] == "root"
