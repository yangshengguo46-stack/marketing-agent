# RoleOS peer tools in the Marketing Lead

Install the shared `roleos` package into this backend's own environment:

```sh
uv pip install --python .venv/bin/python -e /path/to/native-org
```

Configure the native process with `ROLEOS_CONTROL_PLANE_URL` and
`ROLEOS_PEER_TOKEN_PATH` alongside its existing trusted `ROLEOS_BINDING_PATH`.
The control-plane operator binds that credential to the exact company/member,
owner, assistant, thread and source revision. Gateway startup's existing
`register_roleos_marketing_binding` registers the shared directory/capabilities;
a partial config, missing package, unreachable control plane or mismatched token
fails explicitly.

`marketing.peer_tools.tools_for_lead` contributes the shared catalog through both
ordinary and bootstrap Lead assembly, before native authorization/deferred tool
assembly. The host passes a typed PeerTools capability in runtime-only context
after caller merges. Public context dictionaries and JSON RoleOS identities never
activate these tools. Native Marketing tools, account/position authority, model
selection, MCP and memory continue to use their original owners.

The shared catalog includes read_inbox, read_directory, publish_update,
request_help, offer_work, read_blackboard, set_followup, read_receipt and
read_artifact. Stable operation IDs make retries idempotent. The host's ordinary
EmployeeBridge installs shared PeerEventRouter for receipt subscriptions. Due
followups use the same durable WorkRequest queue. Artifact reads take a scoped
receipt ID and output index rather than an arbitrary URL.

Full host setup and the real multi-process one-goal runner live in the RoleOS
package's `docs/native-peer-tools.md` and `tests/run_native_peer_acceptance.py`.
The runner uses actual native catalogs/tools/HTTP/SQL/file receipts while replacing
only the chat model with a deterministic provider in a disposable host composition.
