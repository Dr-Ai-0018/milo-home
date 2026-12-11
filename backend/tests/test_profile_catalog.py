"""Explicit review selection does not rewrite a frozen native identity or routing."""

import json
from types import SimpleNamespace

import pytest
from test_codex_config import PROFILE, profile

from milo_home.activity_billing import require_equivalent_profile
from milo_home.codex_config import NewawzConfig
from milo_home.codex_execution_policy import NativeExecutionPolicy
from milo_home.codex_rpc import ProtocolError
from milo_home.native_network_policy import network_command


@pytest.fixture
def catalog_case(tmp_path):
    catalog = tmp_path / "models.json"
    data = {
        "models": [
            {"slug": model, "auto_review_model_override": "codex-auto-review"}
            for model in ("synthetic-model", "synthetic-next-model")
        ]
        + [{"slug": "codex-auto-review", "supported_in_api": True}]
    }
    catalog.write_text(json.dumps(data))
    catalog.chmod(0o600)
    source = "model_catalog_json = " + json.dumps(str(catalog)) + "\n" + PROFILE
    return catalog, data, profile(tmp_path, source)


def test_startup_pins_reviewer_and_keeps_frozen_bytes_and_original_argv(catalog_case, tmp_path):
    _, _, source = catalog_case
    plain = tmp_path / "plain.toml"
    plain.write_text(PROFILE)
    plain.chmod(0o600)
    original = NewawzConfig.load(plain)
    selected = NewawzConfig.load(source)
    assert selected.content == original.content and selected.digest == original.digest
    argv = ["/synthetic/codex", "app-server", "--stdio"]
    runtime = SimpleNamespace(
        network_policy=None, execution_policy=NativeExecutionPolicy.AUTO_REVIEW
    )
    result = network_command(runtime, selected, argv)
    assert 'approval_policy="on-request"' in result
    assert 'sandbox_mode="workspace-write"' in result
    assert 'approvals_reviewer="auto_review"' in result
    assert "model_catalog_json=" + json.dumps(str(selected.model_catalog.path)) in result
    assert argv == ["/synthetic/codex", "app-server", "--stdio"]
    assert selected.with_model("synthetic-next-model").model_catalog == selected.model_catalog


def test_catalogue_drift_refuses_a_launch_and_model_reselection(catalog_case):
    path, data, source = catalog_case
    selected = NewawzConfig.load(source)
    data["models"][0]["auto_review_model_override"] = "unexpected-reviewer"
    path.write_text(json.dumps(data))
    runtime = SimpleNamespace(
        network_policy=None, execution_policy=NativeExecutionPolicy.AUTO_REVIEW
    )
    with pytest.raises(ValueError, match="changed"):
        network_command(runtime, selected, ["/synthetic/codex", "app-server", "--stdio"])
    with pytest.raises(ValueError, match="changed"):
        selected.model_catalog.summary()
    with pytest.raises(ValueError):
        selected.with_model("synthetic-next-model")


@pytest.mark.parametrize(
    "damage",
    ["missing-reviewer", "duplicate", "unsupported", "other-reviewer", "public", "symlink"],
)
def test_untrusted_or_incomplete_reviewer_catalogue_is_refused(catalog_case, damage):
    path, data, source = catalog_case
    if damage == "missing-reviewer":
        data["models"].pop()
    elif damage == "duplicate":
        data["models"].append(data["models"][0])
    elif damage == "unsupported":
        data["models"][-1]["supported_in_api"] = False
    elif damage == "other-reviewer":
        data["models"][0]["auto_review_model_override"] = "unexpected-reviewer"
    path.write_text(json.dumps(data))
    if damage == "public":
        path.chmod(0o644)
    elif damage == "symlink":
        saved = path.with_suffix(".saved")
        path.rename(saved)
        path.symlink_to(saved)
    with pytest.raises((ValueError, OSError)):
        NewawzConfig.load(source)


def test_activity_cannot_replace_catalogue_and_legacy_launch_is_unchanged(catalog_case, tmp_path):
    _, _, source = catalog_case
    selected = NewawzConfig.load(source)
    plain = tmp_path / "plain.toml"
    plain.write_text(PROFILE)
    plain.chmod(0o600)
    original = NewawzConfig.load(plain)
    with pytest.raises(ValueError, match="catalogue"):
        require_equivalent_profile(original, selected, "synthetic-model")
    require_equivalent_profile(selected, selected, "synthetic-model")
    argv = ["/synthetic/codex", "app-server", "--stdio"]
    runtime = SimpleNamespace(
        network_policy=None, execution_policy=NativeExecutionPolicy.LEGACY_DIRECT
    )
    assert network_command(runtime, original, argv) == argv
    with pytest.raises(ProtocolError, match="auto-review"):
        network_command(runtime, selected, argv)
