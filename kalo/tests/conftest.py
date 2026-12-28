"""Keep local developer credentials and .env flags out of automated tests."""
import pytest
import config


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ENV_PATH", tmp_path / "missing.env")
    for name in ["SARVAM_API_KEY", "MCP_TOKEN", "RUNNER", "KALO_MOCK", "KALO_MOCK_PRISM_FAIL", "KALO_PUBLIC"]:
        monkeypatch.delenv(name, raising=False)
