"""The MCP tools server.

It offers 4 tools to the agents over MCP (streamable HTTP):
get_order, check_policy, get_customer_history and flag_ring.
All 4 tools only read from the database. No tool can change a refund.

Agents never call this server directly: ContextForge sits in front of it.
"""

from __future__ import annotations

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

import tools

# Create the MCP server. Each function below with @mcp.tool() becomes one tool.
mcp = MCPServer("returnguard-tools", instructions="ReturnGuard return-review tools")


@mcp.tool()
def get_order(order_id: str) -> dict:
    """Get an order and the items in it, using the order id."""
    return tools.get_order(order_id)


@mcp.tool()
def check_policy(category: str, days_since_order: int, refund_amount: float) -> dict:
    """Get the current return-policy text, and check the return window and high-value rule."""
    return tools.check_policy(category, days_since_order, refund_amount)


@mcp.tool()
def get_customer_history(user_id: str) -> dict:
    """Get a customer's number of orders, returns, past denials and return rate."""
    return tools.get_customer_history(user_id)


@mcp.tool()
def flag_ring(user_id: str) -> dict:
    """Find other accounts that share an address, device or payment card with this customer."""
    return tools.flag_ring(user_id)


# Only accept requests from inside the Docker network (the service name) or localhost.
_sec = TransportSecuritySettings(
    allowed_hosts=[
        "mcp-server:8070",
        "mcp-server",
        "localhost:8070",
        "localhost",
        "127.0.0.1:8070",
        "127.0.0.1",
    ],
    allowed_origins=["*"],
)
# Serve the tools over streamable HTTP on port 8070.
app = mcp.streamable_http_app(transport_security=_sec)

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8070)
