"""Creates the MCP server and registers every tool, resource and prompt on it."""
from mcp.server.mcpserver import MCPServer

from server import resources, tools_change, tools_read

mcp = MCPServer(
    name="veldra-ops",
    instructions="Veldra operations tools. Production changes are checked against company policy inside each tool.",
    log_level="WARNING",
)
tools_read.register(mcp)
tools_change.register(mcp)
resources.register(mcp)
