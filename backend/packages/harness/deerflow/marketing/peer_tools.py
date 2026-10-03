"""Thin native catalog integration for registered RoleOS Marketing runs."""

from deerflow.config.paths import make_safe_user_id


def host_peer_tools(binding):
    import os

    if not os.environ.get("ROLEOS_CONTROL_PLANE_URL") and not os.environ.get("ROLEOS_PEER_TOKEN_PATH"):
        return None
    try:
        from roleos.peer_tools import from_host_binding
    except ImportError as exc:
        raise RuntimeError("RoleOS peer tools require the shared roleos package installed in this native environment") from exc
    return from_host_binding(binding)


def tools_for_lead(config):
    context = config.get("context") or {}
    client = context.get("__roleos_peer_tools")
    if client is None or isinstance(client, (dict, str, list)):
        return []
    from roleos.peer_tools import PeerTools, langchain_tools

    if not isinstance(client, PeerTools):
        raise ValueError("RoleOS tools require a native host capability")
    if client.employee.member_id != "marketing" or make_safe_user_id(client.employee.native_owner_id) != context.get("user_id"):
        raise ValueError("RoleOS capability owner mismatch")
    return langchain_tools(client)
