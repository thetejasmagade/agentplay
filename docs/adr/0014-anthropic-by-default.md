# ADR-0014: The Anthropic SDK installed by default, and a `claude` preset
- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR-0003](0003-model-neutral.md), [ADR-0005](0005-provider-presets.md)

## Context
Claude needed one more step than other hosted models: `pip install agentplaykit` gave the
OpenAI-compatible presets with the standard library alone, but `use: anthropic` failed until
the user also installed the `anthropic` extra. Users asked for Claude to work straight after
install, both through the full SDK adapter and through the same preset table as other
services.

## Decision
- The Anthropic SDK (`anthropic`) becomes a core dependency, so `pip install agentplaykit`
  can run `use: anthropic`. The SDK is MIT-licensed and its dependencies pass the licence
  check (CONTRIBUTING).
- The `anthropic` extra stays, empty in effect, so `pip install "agentplaykit[anthropic]"`
  in existing docs and scripts keeps working.
- The SDK is still imported only inside the `anthropic` adapter. Core never imports it, and
  the core and generic adapters keep working if it is missing (for example, a vendored copy
  installed with `--no-deps`); the error then names `pip install anthropic`.
- A new preset, `claude`, points `chat_api` at Anthropic's OpenAI-compatible endpoint
  (`https://api.anthropic.com/v1`, key `ANTHROPIC_API_KEY`). It is named `claude` because
  `anthropic` is already the SDK adapter. The preset follows the endpoint's limits: it never
  forces a tool call, it marks structured output `strict`, and it refuses `json_mode`.
- The `anthropic` adapter stays the recommended way to run Claude: Anthropic describes the
  compatible endpoint as meant for testing and comparing models, not for production.

## Consequences
One extra dependency tree (the SDK and its HTTP and validation libraries) for every install.
The core still names no vendor and the SDK adapter stays an ordinary built-in adapter
(ADP-001); other vendor SDKs (`mcp`, `transformers`) remain optional extras. This is a
deliberate exception to ADR-0003's "SDK adapters are optional extras", made because Claude is
the most requested hosted model; adding another vendor SDK to the core needs its own ADR.
