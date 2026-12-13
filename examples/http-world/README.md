# A world in Node.js

`server.js` is a complete AgentPlay world in about 100 lines of JavaScript with no
dependencies. It speaks the [world protocol](../../docs/guides/http-worlds.md) (SPEC-034):
AgentPlay starts it, plays the game through it, and stops it.

```bash
agentplaykit test examples/http-world/scenario.yaml   # check the server against the protocol
agentplaykit play examples/http-world/scenario.yaml   # play one game
```

The game: players `a` and `b` take turns adding 1, 2 or 3 to a total, and whoever reaches the
target wins. The seed sets the target.
