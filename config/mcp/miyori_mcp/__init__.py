"""Miyori MCP sidecars.

Each module is a FastMCP server exposing streamable-http on its own port:

    docs_srv   :9101   read/write/convert documents
    comfy_srv  :9102   image + video generation on the content card
    onec_srv   :9103   1C production OData, read-only by default
    media_srv  :9104   vision over images and sampled video frames
    shell_srv  :9105   local + SSH command execution, default-denied
"""

__all__ = ["common"]
