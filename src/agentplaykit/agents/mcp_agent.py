# SPDX-License-Identifier: MIT
"""An MCP server tool as an agent (ADP-019). Needs Python 3.10+ and the MCP SDK:
pip install "agentplaykit[mcp]".

Each turn the server is started over stdio and its tool (default `act`) is called with one
argument, `request`. The tool returns the Reply as JSON text (or structured content). Config:

    command (required)   a list such as ["python", "my_server.py"]
    tool                 tool name (default "act")
    timeout_s            seconds per turn (default 60)
    pass_env             environment variables to pass to the server (SEC-010)
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from agentplaykit.agents.config import ConfigError, flag
from agentplaykit.agents.proc import check_pass_env, minimal_env
from agentplaykit.agents.prompting import action_key, parse_text_reply, reply_from
from agentplaykit.core import Agent, AgentError, ProviderError


class McpAgent(Agent):
    kind = "mcp"

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(config)
        command = self.config.get("command")
        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(x, str) for x in command)
        ):
            raise ConfigError(
                'the mcp adapter needs "command" in its config',
                'add "command: [python, my_server.py]" under the agent\'s config',
            )
        try:
            import mcp  # noqa: F401
        except ImportError as exc:
            raise ImportError(
                'the mcp adapter needs the MCP SDK (Python 3.10+): pip install "agentplaykit[mcp]"'
            ) from exc
        self.command: List[str] = command
        self.tool = str(self.config.get("tool", "act"))
        self.strict = flag(self.config, "strict_replies", "mcp")
        self.pass_env = check_pass_env(self.config.get("pass_env"))
        self.timeout = float(self.config.get("timeout_s", 60))

    async def _call(self, request: Dict[str, Any]) -> Any:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(
            command=self.command[0], args=self.command[1:], env=minimal_env(self.pass_env)
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            return await session.call_tool(self.tool, {"request": request})

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        try:
            result = asyncio.run(asyncio.wait_for(self._call(request), self.timeout))
        except asyncio.TimeoutError:
            raise AgentError(
                f"no reply from MCP tool {self.tool!r} within {self.timeout:g} s"
            ) from None
        except OSError as exc:
            raise ProviderError(
                f"cannot start MCP server {self.command[0]!r}: {exc}", retryable=False
            ) from exc
        texts = [
            getattr(part, "text", "")
            for part in getattr(result, "content", None) or []
            if getattr(part, "type", None) == "text"
        ]
        failed = getattr(result, "is_error", None) or getattr(result, "isError", False)
        if failed:
            raise AgentError(f"MCP tool {self.tool!r} failed: {' '.join(texts)[:300]}")
        structured = getattr(result, "structured_content", None) or getattr(
            result, "structuredContent", None
        )
        if isinstance(structured, dict) and action_key(structured, self.strict):
            return reply_from(structured, request.get("actions"), "json", self.strict)
        return parse_text_reply("\n".join(texts), request.get("actions"), self.strict)
