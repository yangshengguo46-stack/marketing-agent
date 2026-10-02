"""Keep legacy helper imports usable alongside package-based test fixtures."""

from importlib import import_module

import pytest


@pytest.mark.parametrize(
    ("module_name", "helper_name"),
    [
        ("support.detectors.blocking_io_runtime", "detect_blocking_io_strict"),
        ("_router_auth_helpers", "make_authed_test_app"),
        ("_agent_e2e_helpers", "build_single_tool_call_model"),
    ],
)
def test_legacy_helpers_import_under_packaged_test_collection(module_name, helper_name):
    module = import_module(module_name)
    assert callable(getattr(module, helper_name))
