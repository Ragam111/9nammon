"""Placeholders for work this machine should not load yet.

An MCP server is out of scope: ``McpEndpoint`` exists so callers can depend on a
stable name, and every method raises NotImplementedError without binding a port.

``RagIndex`` used to be a stub here. It is now the stdlib BM25 index in
``lca_core.rag`` (no vector DB, no model). It is re-exported under the old name.
"""

from __future__ import annotations

from lca_core.rag import RagIndex

__all__ = ["McpEndpoint", "RagIndex"]

_MCP = "MCP server is not enabled (no extra process)"


class McpEndpoint:
    def list_tools(self) -> list:
        raise NotImplementedError(_MCP)

    def call_tool(self, name: str, arguments: dict) -> dict:
        raise NotImplementedError(_MCP)
