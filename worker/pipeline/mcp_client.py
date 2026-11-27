"""How agents call their MCP tools.

MCP (Model Context Protocol) is a standard way for agents to call tools.
Our tools run on the MCP server (mcp-server/). The agents never call it directly:
IBM ContextForge sits in front of it, and gives each agent its own "virtual server"
that only shows that agent's tools.

Before every tool call we ask OPA whether this agent is allowed to use this tool.
If not, the call is refused.
"""

from __future__ import annotations

import json
import threading
import time

import jwt
import structlog
from langchain_mcp_adapters.client import MultiServerMCPClient

from pipeline import opa

log = structlog.get_logger()

# Tool permissions are checked in three layers:
#   1. OPA (infra/opa/authz.rego), asked before every call.
#   2. This copy of the same rules, used only when OPA cannot be reached.
#   3. ContextForge's tool list for each agent. It hides tools but does NOT block a
#      direct call to them, so layers 1 and 2 are what really stop a call.
# This is a copy of `tool_grants` in infra/opa/authz.rego.
AGENT_TOOL_GRANTS: dict[str, set[str]] = {
    "intake": {"get_order"},
    "policy": {"check_policy"},
    "behavior": {"get_customer_history", "flag_ring"},
    "decision": {"get_order", "check_policy", "get_customer_history"},
    "planner": set(),
    "image": set(),
    "critic": set(),
    "explanation": set(),
}

_lock = threading.Lock()
_config_cache: dict | None = None
_tokens: dict[str, str] = {}
_tools_cache: dict[str, dict] = {}


def read_agent_servers(mcp_secret: dict) -> dict:
    """Read the {agent: server_id} map saved in Vault (stored as JSON text)."""
    servers = mcp_secret.get("agent_servers") or "{}"
    if isinstance(servers, str):
        return json.loads(servers)
    return servers


def get_mcp_config() -> dict:
    """Read the ContextForge settings from Vault:
    {gateway_url, jwt_secret, agent_servers: {agent: server_id}}

    The result is cached only once `agent_servers` is filled in.
    `make up` starts the worker before `make ai-setup` writes `agent_servers`,
    so until then we read Vault again on every call (no worker restart needed).
    """
    global _config_cache
    if _config_cache is not None:
        return _config_cache

    with _lock:
        if _config_cache is not None:
            return _config_cache

        from pipeline.settings import _read

        mcp_secret = _read("mcp")
        agent_servers = read_agent_servers(mcp_secret)
        if not agent_servers:
            # The cached Vault value may be from before `make ai-setup`, so read again.
            _read.cache_clear()
            mcp_secret = _read("mcp")
            agent_servers = read_agent_servers(mcp_secret)

        config = {
            "gateway_url": mcp_secret["gateway_url"],
            "jwt_secret": mcp_secret["jwt_secret"],
            "agent_servers": agent_servers,
        }
        if agent_servers:
            _config_cache = config
        return config


def get_agent_token(agent: str) -> str:
    """Create the agent's own ContextForge login token (one per agent).

    It is signed with the gateway's secret, the same way
    `mcpgateway.utils.create_jwt_token` does it, and is valid for 1 hour.
    """
    if agent not in _tokens:
        with _lock:
            if agent not in _tokens:
                _tokens[agent] = jwt.encode(
                    {"username": f"agent-{agent}", "exp": int(time.time()) + 3600},
                    get_mcp_config()["jwt_secret"],
                    algorithm="HS256",
                )
    return _tokens[agent]


def is_granted(agent: str, tool: str) -> bool:
    """Ask OPA whether this agent may use this tool.
    If OPA cannot be reached, use the copy of the rules in this file.
    """
    return opa.allowed(
        "returnguard/authz/allow_tool",
        {"agent": agent, "tool": tool},
        offline=tool in AGENT_TOOL_GRANTS.get(agent, set()),
    )


def assert_grant(agent: str, tool: str) -> None:
    """Stop with an error if the agent may not use this tool."""
    if not is_granted(agent, tool):
        granted = sorted(AGENT_TOOL_GRANTS.get(agent, set())) or "none"
        raise PermissionError(
            f"agent '{agent}' is not granted MCP tool '{tool}' (granted: {granted})"
        )


async def get_agent_tools(agent: str) -> dict:
    """Connect to the agent's own ContextForge virtual server and load its tools.

    Returns {tool_name: tool}. The tools are loaded once per agent and reused.
    """
    if agent in _tools_cache:
        return _tools_cache[agent]

    config = get_mcp_config()
    server_id = config["agent_servers"].get(agent)
    if not server_id:
        raise RuntimeError(
            f"no ContextForge virtual server for agent '{agent}' (run scripts/mcp_setup.py)"
        )

    client = MultiServerMCPClient(
        {
            f"contextforge_{agent}": {
                "url": f"{config['gateway_url']}/servers/{server_id}/mcp",
                "headers": {"Authorization": f"Bearer {get_agent_token(agent)}"},
                "transport": "streamable_http",
            },
        }
    )
    tools = await client.get_tools()

    _tools_cache[agent] = {tool.name: tool for tool in tools}
    return _tools_cache[agent]


def read_tool_result(result) -> dict:
    """Turn the tool's answer into a Python dictionary.

    The MCP tool answers with JSON text. LangChain gives it back either as a plain
    string or as a list of content blocks like [{"type": "text", "text": "..."}].
    """
    if isinstance(result, list):
        result = "".join(
            block.get("text", "") for block in result if isinstance(block, dict)
        )
    return json.loads(result)


async def call(agent: str, tool: str, **arguments) -> dict:
    """Call `tool` as `agent`, through that agent's ContextForge virtual server.

    Example:
        order = await call("intake", "get_order", order_id="...")

    Raises PermissionError if the agent is not allowed to use the tool.
    """
    assert_grant(agent, tool)

    tools = await get_agent_tools(agent)

    # ContextForge names each tool "returnguard-tools-<tool-name>".
    tool_name = f"returnguard-tools-{tool.replace('_', '-')}"
    if tool_name not in tools:
        raise RuntimeError(f"MCP tool '{tool_name}' not found for agent '{agent}'")

    result = await tools[tool_name].ainvoke(arguments)
    log.info("mcp.call", agent=agent, tool=tool)
    return read_tool_result(result)
