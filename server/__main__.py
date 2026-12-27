"""python -m server: run the MCP server over stdio."""
from server.app import mcp

if __name__ == "__main__":
    mcp.run("stdio")  # stdout belongs to the protocol, so nothing in this package may print()
