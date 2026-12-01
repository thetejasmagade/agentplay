# SPDX-License-Identifier: MIT
"""An agent as a plain program: read one JSON Request per line, print one JSON Reply per line.

Any language works the same way. This one plays tic-tac-toe: center first, then the first free cell.
"""

import json
import sys

for line in sys.stdin:
    request = json.loads(line)
    legal = request["actions"]
    move = 4 if 4 in legal else legal[0]
    reply = {"action": move, "reasoning": "center if free, else the first free cell"}
    if request["inbox"]:
        reply["say"] = [{"to": request["inbox"][-1]["from"], "text": "Thanks, noted."}]
    print(json.dumps(reply), flush=True)
