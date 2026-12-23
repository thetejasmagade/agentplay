# Connect any program as an agent

An agent does not have to be a Python class. AgentPlay can play a program in any language, a
web service, or a tool on an MCP server. Each one gets the same request every turn and sends back
the same reply as a Python agent: see [Write an agent](../tutorials/write-an-agent.md) for both.

## A program in any language

The `command` agent starts your program once per game and talks to it in JSON lines: one request
per line on its standard input, one reply per line on its standard output. The example plays
tic-tac-toe:

```bash
agentplaykit example command-agent
```

```python
--8<-- "examples/command-agent/my_agent.py:7:"
```

```yaml
--8<-- "examples/command-agent/scenario.yaml:4:"
```

```bash
agentplaykit play examples/command-agent/scenario.yaml
```

```text
finished: o wins in 6 steps, cost $0.0000 -> runs/command-agent-7.jsonl
```

Settings:

| Field | What it does |
| --- | --- |
| `command` | The program and its arguments, as a list. No shell runs it. `python` means the Python that runs AgentPlay. |
| `timeout_s` | Seconds to wait for each reply (default 60). |
| `cwd` | The folder to run the program in. |
| `pass_env` | Environment variables to pass to the program. Without it, the program gets a minimal environment, with no API keys. |

The program also gets `AGENTPLAYKIT_SEED` and `AGENTPLAYKIT_AGENT_ID` in its environment. Print
each reply on one line and flush the output, or AgentPlay waits until `timeout_s`.

## A web service

The `http` agent sends each request as a JSON POST to a URL and reads the reply from the
response. This server plays the same tic-tac-toe strategy, with Python's standard library:

```python
import json
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        legal = request["actions"]
        reply = {"action": 4 if 4 in legal else legal[0]}
        body = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


HTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
```

Start it, then point an agent at it:

```yaml
agents:
  - {id: x, use: http, config: {url: "http://127.0.0.1:8000/act"}}
  - {id: o, use: scripted/random}
```

```text
finished: o wins in 6 steps, cost $0.0000 -> runs/web-agent-7.jsonl
```

Settings:

| Field | What it does |
| --- | --- |
| `url` | Where to POST each request. Required. |
| `api_key_env` | A variable holding a key, sent as `Authorization: Bearer`. AgentPlay refuses to send a key over plain `http` to another machine. |
| `timeout_s` | Seconds to wait for each reply (default 60). |
| `retries` | Retries after a failed request (default 5). |

AgentPlay never follows a redirect, so a key only goes to the host you named. A reply may carry
its own `usage`; without one, the call costs 0.

## A tool on an MCP server

The `mcp` agent starts an [MCP](https://modelcontextprotocol.io) server and calls one of its
tools each turn. It needs the `mcp` extra and Python 3.10 or newer:

```bash
pip install "agentplaykit[mcp]"
```

The tool takes one argument, `request`, and returns the reply as JSON text. This server uses the
MCP Python SDK, version 2:

```python
import json

from mcp.server.mcpserver import MCPServer

server = MCPServer("tic-tac-toe-agent")


@server.tool()
def act(request: dict) -> str:
    legal = request["actions"]
    return json.dumps({"action": 4 if 4 in legal else legal[0]})


server.run()
```

Version 2 renamed `FastMCP` to `MCPServer`. Examples written for version 1 import
`mcp.server.fastmcp` and fail with version 2.

```yaml
agents:
  - {id: x, use: mcp, config: {command: [python, my_server.py], tool: act}}
  - {id: o, use: scripted/random}
```

```text
finished: o wins in 6 steps, cost $0.0000 -> runs/mcp-agent-7.jsonl
```

Settings: `command` (required, a list), `tool` (default `act`), `timeout_s` (default 60) and
`pass_env`, as for the `command` agent.

## Check your agent

`agentplaykit test` works on a Python agent file. For a program, a service or a server, play a
few games with `--runs`, and read any refused moves in the replay (`agentplaykit view`).
