"""Tests for ProjectConfig loading from spectral.toml."""

import pytest

from spectral.core.project import ProjectConfig, SubModelConfig, SurfaceConfig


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

    def test_params_section(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "model.fizz"

[params]
instance_name = "openshift-gitops"
namespace = "openshift-gitops"

[surfaces.cli]
stubs = "stubs.py"
""")

        config = ProjectConfig.load(toml)
        assert config.params["instance_name"] == "openshift-gitops"
        assert config.params["namespace"] == "openshift-gitops"

    def test_sub_model_config(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "operator.fizz"

[surfaces.cli]
stubs = "operator_stubs.py"

[sub_models.argocd]
spec = "argocd_instance.fizz"
created_by = "CreateArgoCD"
destroyed_by = "DeleteArgoCD"
instance_var = "instance_name"
ready_when = "argocd_instances[instance_name]['phase'] == 'Available'"
params = {namespace = "ns"}

[sub_models.argocd.surfaces.cli]
stubs = "argocd_stubs.py"
binary = "argocd"
""")

        config = ProjectConfig.load(toml)
        assert "argocd" in config.sub_models

        sm = config.sub_models["argocd"]
        assert sm.spec == "argocd_instance.fizz"
        assert sm.created_by == "CreateArgoCD"
        assert sm.destroyed_by == "DeleteArgoCD"
        assert sm.instance_var == "instance_name"
        assert sm.ready_when == "argocd_instances[instance_name]['phase'] == 'Available'"
        assert sm.param_mapping == {"namespace": "ns"}

        assert "cli" in sm.surfaces
        assert sm.surfaces["cli"].stubs == "argocd_stubs.py"
        assert sm.surfaces["cli"].params["binary"] == "argocd"

    def test_sub_model_paths(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "operator.fizz"

[surfaces.cli]
stubs = "operator_stubs.py"

[sub_models.argocd]
spec = "argocd.fizz"
created_by = "Create"
destroyed_by = "Delete"
instance_var = "name"

[sub_models.argocd.surfaces.cli]
stubs = "argocd_stubs.py"
""")

        config = ProjectConfig.load(toml)
        assert config.sub_model_spec_path("argocd") == tmp_path.resolve() / "argocd.fizz"
        assert config.sub_model_stubs_path("argocd", "cli") == tmp_path.resolve() / "argocd_stubs.py"

    def test_sub_model_missing_spec_raises(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "operator.fizz"

[surfaces.cli]
stubs = "stubs.py"

[sub_models.argocd]
created_by = "Create"
""")

        with pytest.raises(ValueError, match="spec"):
            ProjectConfig.load(toml)

    def test_no_sub_models(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "model.fizz"

[surfaces.cli]
stubs = "stubs.py"
""")

        config = ProjectConfig.load(toml)
        assert config.sub_models == {}
        assert config.params == {}
