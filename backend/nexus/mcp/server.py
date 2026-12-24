"""Read-only MCP server over streamable HTTP. Bearer token required; no tool can change anything."""
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

from ..config import get_settings
from ..control.queries import MCP_TOOLS
from ..security import same


def build() -> tuple[MCPServer, object]:
    m = MCPServer("tomato-nexus", instructions="Read-only platform intelligence for Tomato Nexus. Amounts are INR, metered at list price. Answer only from tool results.")
    for f in MCP_TOOLS.values():
        m.tool()(f)
    # The bearer check below protects the endpoint; the public host name varies per deployment.
    app = m.streamable_http_app(streamable_http_path="/", stateless_http=True, json_response=True, transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            auth = dict(scope["headers"]).get(b"authorization", b"").decode()
            if not same(auth, f"Bearer {get_settings().mcp_token}"):
                return await JSONResponse({"error": "A valid MCP token is required."}, 401)(scope, receive, send)
        await app(scope, receive, send)

    return m, guarded
