"""Tests for ProjectConfig loading from spectral.toml."""

import pytest

from spectral.core.project import ProcessConfig, ProjectConfig, SubModelConfig, SurfaceConfig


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

    def test_nested_sub_models(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "operator.fizz"

[surfaces.cli]
stubs = "operator_stubs.py"

[sub_models.argocd]
spec = "argocd.fizz"
created_by = "CreateArgoCD"
destroyed_by = "DeleteArgoCD"
instance_var = "instance_name"

[sub_models.argocd.surfaces.cli]
stubs = "argocd_stubs.py"

[sub_models.argocd.sub_models.app]
spec = "app.fizz"
created_by = "CreateApp"
destroyed_by = "DeleteApp"
instance_var = "app_name"
ready_when = "apps[app_name]['status'] == 'Synced'"
params = {namespace = "ns"}

[sub_models.argocd.sub_models.app.surfaces.cli]
stubs = "app_stubs.py"
""")

        config = ProjectConfig.load(toml)
        assert "argocd" in config.sub_models

        argocd = config.sub_models["argocd"]
        assert "app" in argocd.sub_models

        app = argocd.sub_models["app"]
        assert app.spec == "app.fizz"
        assert app.created_by == "CreateApp"
        assert app.destroyed_by == "DeleteApp"
        assert app.instance_var == "app_name"
        assert app.ready_when == "apps[app_name]['status'] == 'Synced'"
        assert app.param_mapping == {"namespace": "ns"}
        assert "cli" in app.surfaces
        assert app.surfaces["cli"].stubs == "app_stubs.py"

    def test_duplicate_sub_model_names_raises(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "operator.fizz"

[surfaces.cli]
stubs = "stubs.py"

[sub_models.child]
spec = "child.fizz"
created_by = "Create"
destroyed_by = "Delete"
instance_var = "name"

[sub_models.child.sub_models.child]
spec = "grandchild.fizz"
created_by = "CreateInner"
destroyed_by = "DeleteInner"
instance_var = "inner_name"
""")

        with pytest.raises(ValueError, match="Duplicate sub-model name 'child'"):
            ProjectConfig.load(toml)

    def test_deeply_nested_sub_models(self, tmp_path):
        """Three levels of nesting."""
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "root.fizz"

[surfaces.cli]
stubs = "root_stubs.py"

[sub_models.level1]
spec = "l1.fizz"
created_by = "CreateL1"
destroyed_by = "DeleteL1"
instance_var = "l1_id"

[sub_models.level1.sub_models.level2]
spec = "l2.fizz"
created_by = "CreateL2"
destroyed_by = "DeleteL2"
instance_var = "l2_id"

[sub_models.level1.sub_models.level2.sub_models.level3]
spec = "l3.fizz"
created_by = "CreateL3"
destroyed_by = "DeleteL3"
instance_var = "l3_id"
""")

        config = ProjectConfig.load(toml)
        l1 = config.sub_models["level1"]
        l2 = l1.sub_models["level2"]
        l3 = l2.sub_models["level3"]
        assert l3.spec == "l3.fizz"
        assert l3.created_by == "CreateL3"
        assert l3.instance_var == "l3_id"

    def test_destroyed_by_list(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "operator.fizz"

[surfaces.cli]
stubs = "stubs.py"

[sub_models.rollout]
spec = "rollout.fizz"
created_by = "EnableRollout"
destroyed_by = ["DisableRollout", "DeleteApp"]
instance_var = "app_name"
""")

        config = ProjectConfig.load(toml)
        sm = config.sub_models["rollout"]
        assert sm.destroyed_by == ["DisableRollout", "DeleteApp"]

    def test_destroyed_by_string(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "operator.fizz"

[surfaces.cli]
stubs = "stubs.py"

[sub_models.child]
spec = "child.fizz"
created_by = "Create"
destroyed_by = "Delete"
instance_var = "name"
""")

        config = ProjectConfig.load(toml)
        sm = config.sub_models["child"]
        assert sm.destroyed_by == "Delete"

    def test_faults_config(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "model.fizz"

[surfaces.cli]
stubs = "stubs.py"

[faults]
enabled = ["drop", "partition", "crash", "restart"]
max_drops = 5
max_partitions = 3
max_crashes = 1
""")

        config = ProjectConfig.load(toml)
        assert config.faults.enabled == ["drop", "partition", "crash", "restart"]
        assert config.faults.max_drops == 5
        assert config.faults.max_partitions == 3
        assert config.faults.max_crashes == 1

    def test_no_faults_config_defaults_empty(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "model.fizz"

[surfaces.cli]
stubs = "stubs.py"
""")

        config = ProjectConfig.load(toml)
        assert config.faults.enabled == []

    def test_processes_config(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "model.fizz"

[surfaces.cli]
stubs = "stubs.py"

[processes.hub]
namespace = "argocd"
kubeconfig = "~/.kube/hub.yaml"

[processes.hub.surfaces.cli]
stubs = "hub_stubs.py"

[processes.agent]
kubeconfig_template = "~/.kube/agent-{id}.yaml"

[processes.agent.surfaces.cli]
stubs = "agent_stubs.py"
""")

        config = ProjectConfig.load(toml)
        assert "hub" in config.processes
        assert "agent" in config.processes
        hub = config.processes["hub"]
        assert hub.params["namespace"] == "argocd"
        assert hub.params["kubeconfig"] == "~/.kube/hub.yaml"
        assert "cli" in hub.surfaces
        assert hub.surfaces["cli"].stubs == "hub_stubs.py"

    def test_no_processes_defaults_empty(self, tmp_path):
        toml = tmp_path / "spectral.toml"
        toml.write_text("""\
[project]
spec = "model.fizz"

[surfaces.cli]
stubs = "stubs.py"
""")

        config = ProjectConfig.load(toml)
        assert config.processes == {}
