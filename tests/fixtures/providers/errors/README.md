# Provider error bodies (SPEC-023 ERR-018)

Error replies in the shapes each service sends, used to test that AgentPlay reads every shape
(ERR-005) and maps it to the right code (ERR-006). They follow each service's documented error
format; the Gemini message is the one a real run received. Keys and ids are fake.

| File | Status | Shape |
| --- | --- | --- |
| `gemini_404_retired.json` | 404 | a list of error objects |
| `openrouter_429_upstream.json` | 429 | OpenRouter's `metadata.raw` and `provider_name` |
| `openrouter_402_credits.json` | 402 | an error object |
| `openai_401.json` | 401 | an error object with `type` and `code` |
| `openai_429_quota.json` | 429 | quota, not rate |
| `anthropic_429.json` | 429 | Anthropic's error `type` |
| `anthropic_529.json` | 529 | Anthropic's "overloaded" |
| `ollama_404.json` | 404 | `error` as a plain string |
| `huggingface_400.json` | 400 | a model no provider serves |
| `groq_400_model.json` | 400 | a decommissioned model |
| `cloudflare_502.html` | 502 | an HTML page |
