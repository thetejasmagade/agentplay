# SPDX-License-Identifier: MIT
"""Any agent behind a URL (ADP-004): POSTs the Request as JSON, reads the Reply as JSON.

Config: url (required), api_key_env (sent as a Bearer token), timeout_s (60), retries (2).
The reply may include its own `usage`; without it the call costs 0.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional

from agentplaykit.agents._http import Transport, post_json, urllib_transport
from agentplaykit.agents.config import check_key_transport, read_key, require
from agentplaykit.core import Agent, AgentError


class HttpAgent(Agent):
    kind = "http"

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        *,
        transport: Optional[Transport] = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(config)
        self.url = require(self.config, "url", "http", "http://localhost:8000/act")
        self.key = read_key(self.config.get("api_key_env"))
        check_key_transport(self.url, self.key, self.config)
        self.transport = transport or urllib_transport
        self.sleep = sleep

    def secrets(self) -> List[str]:
        return [self.key] if self.key else []

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        data, retries = post_json(
            self.url,
            request,
            headers={"Authorization": f"Bearer {self.key}"} if self.key else {},
            timeout=float(self.config.get("timeout_s", 60)),
            retries=int(self.config.get("retries", 2)),
            sleep=self.sleep,
            transport=self.transport,
            secrets=self.secrets(),
        )
        if not isinstance(data, dict) or "action" not in data:
            raise AgentError(
                f'the reply from {self.url} must be a JSON object with an "action" field'
            )
        if retries:
            meta = data.get("meta")
            data["meta"] = {**(meta if isinstance(meta, dict) else {}), "retries": retries}
        return data
