"""Native Lead catalog boundary; shared HTTP tools are host capabilities."""

import pytest
from test_roleos_binding import _binding

from deerflow.marketing.roleos_binding import inject_roleos_binding_context


def test_peer_capability_is_stripped_without_trusted_binding():
    config = {"context": {"__roleos_peer_tools": {"actor": "ceo"}}, "configurable": {"__roleos_peer_tools": "forged"}}
    inject_roleos_binding_context(config, None)
    assert "__roleos_peer_tools" not in config["context"]
    assert "__roleos_peer_tools" not in config["configurable"]


def test_catalog_requires_host_capability_and_preserves_binding_identity():
    from roleos.coordination_models import EmployeeRecord
    from roleos.peer_tools import PEER_TOOL_NAMES, PeerTools

    from deerflow.marketing.peer_tools import tools_for_lead

    binding = _binding()
    record = EmployeeRecord(**{**binding.model_dump(), "bridge_endpoint": "http://control"})
    client = PeerTools("http://control", token="host-token", employee=record)
    config = {"context": {"user_id": __import__("deerflow.config.paths", fromlist=["make_safe_user_id"]).make_safe_user_id(binding.native_owner_id)}, "configurable": {}}
    inject_roleos_binding_context(config, binding, peer_tools=client)
    tools = tools_for_lead(config)
    assert {tool.name for tool in tools} == PEER_TOOL_NAMES
    for tool in tools:
        assert not {"actor", "company_id", "source_revision", "native_owner_id"} & tool.args_schema.model_fields.keys()
    assert tools_for_lead({"context": {"roleos_binding": binding.model_dump(), "__roleos_peer_tools": {}}}) == []
    with pytest.raises(Exception):
        next(t for t in tools if t.name == "request_help").invoke({"recipient": "sales", "objective": "x", "criteria": [], "request_id": "one", "actor": "ceo"})
