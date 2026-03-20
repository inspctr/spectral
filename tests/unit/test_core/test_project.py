"""Tests for ProjectConfig loading from spectral.toml."""

import pytest

from spectral.core.project import ProjectConfig, SurfaceConfig


class TestProjectConfig:
    def test_load_from_toml(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "my_model.fizz"
description = "Test project"

[surfaces.cli]
stubs = "cli_stubs.py"
namespace = "test-ns"
timeout = 60

[surfaces.ui]
stubs = "ui_stubs.py"
url = "https://console.example.com"
browser = "chromium"
""")

        config = ProjectConfig.load(toml)

        assert config.spec == "my_model.fizz"
        assert config.description == "Test project"
        assert config.project_dir == tmp_path.resolve()
        assert config.spec_path == tmp_path.resolve() / "my_model.fizz"

        assert "cli" in config.surfaces
        assert "ui" in config.surfaces
        assert config.surfaces["cli"].stubs == "cli_stubs.py"
        assert config.surfaces["cli"].params["namespace"] == "test-ns"
        assert config.surfaces["ui"].params["url"] == "https://console.example.com"

    def test_load_from_directory(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "model.fizz"

[surfaces.cli]
stubs = "stubs.py"
""")

        config = ProjectConfig.load(tmp_path)
        assert config.spec == "model.fizz"
        assert "cli" in config.surfaces

    def test_missing_toml_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="spectral.toml"):
            ProjectConfig.load(tmp_path)

    def test_missing_spec_raises(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
description = "no spec"

[surfaces.cli]
stubs = "stubs.py"
""")

        with pytest.raises(ValueError, match="spec"):
            ProjectConfig.load(toml)

    def test_missing_stubs_raises(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "model.fizz"

[surfaces.cli]
namespace = "test"
""")

        with pytest.raises(ValueError, match="stubs"):
            ProjectConfig.load(toml)

    def test_surface_stubs_path(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "model.fizz"

[surfaces.cli]
stubs = "my_stubs.py"
""")

        config = ProjectConfig.load(toml)
        assert config.surface_stubs_path("cli") == tmp_path.resolve() / "my_stubs.py"

    def test_surface_names(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "model.fizz"

[surfaces.cli]
stubs = "cli.py"

[surfaces.api]
stubs = "api.py"
""")

        config = ProjectConfig.load(toml)
        assert set(config.surface_names()) == {"cli", "api"}

    def test_params_exclude_stubs_key(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "model.fizz"

[surfaces.cli]
stubs = "stubs.py"
namespace = "ns1"
timeout = 300
extra_flag = true
""")

        config = ProjectConfig.load(toml)
        params = config.surfaces["cli"].params
        assert "stubs" not in params
        assert params["namespace"] == "ns1"
        assert params["timeout"] == 300
        assert params["extra_flag"] is True
