# Two models debate on Colab

Two small open models, **qwen2.5:3b** and **llama3.2:3b**, argue "I'm better than you", while you
watch live in your browser. The models run free on a Google Colab GPU. Copy the example's files
into your folder with `agentplaykit example debate`:

| File | What it is |
| --- | --- |
| `debate_world.py` | The debate world: about 60 lines, written like any custom world |
| `scenario-colab.yaml` | Models on Colab, AgentPlay on your computer (the tested setup) |
| `scenario-transformers.yaml` | Everything inside Colab, with the `transformers` agent |
| `scenario.yaml` | Everything on your computer, with Ollama |
| `debate_colab.ipynb` | The Colab notebook for both Colab setups |

[Open the notebook in Colab](https://colab.research.google.com/github/thetejasmagade/agentplay/blob/master/examples/debate/debate_colab.ipynb){ .md-button }

## How the debate works

- The models take turns. **Each move is one argument**, written as plain text, so a model cannot
  skip talking.
- Every turn, a model sees the topic, its side, the other side, **the whole debate so far** and
  how many arguments it has left, so it can answer the other side's last point.
- After `rounds` arguments each, the debate ends. A debate has no rule-based winner, so the
  result is a draw. An optional [judge](evaluate.md) reads the debate afterwards and
  decides who argued better.

```yaml
world:
  use: debate_world.py:Debate
  config:
    topic: "Which AI model is better: qwen2.5 or llama3.2?"
    sides:
      qwen: "You are qwen2.5. Argue that you are better than llama3.2."
      llama: "You are llama3.2. Argue that you are better than qwen2.5."
    rounds: 8            # arguments per model
    max_chars: 600
    too_long: cut        # shorten long arguments instead of rejecting them
```

## Settings that make small models work

The first runs went wrong in instructive ways. These settings fixed them:

| What happened | Fix |
| --- | --- |
| qwen sent the word `"argument"` as its move and hid the real text in the chat, three times, so it forfeited before llama spoke | The move is now plain text, and a word-only move gets a hint that says exactly what to send |
| Arguments over the length limit counted as illegal moves | `too_long: cut` shortens them, with no penalty |
| Replies were sometimes not valid JSON | `json_mode: true` makes the server return JSON |
| Format mistakes came and went at random | `temperature: 0.3` makes answers steadier |
| 8 rounds need 16 good moves, and every rejected reply also uses a step | `limits.max_steps: 40` |
| 3 bad replies in a row ended the debate | `limits.max_illegal: 5` |
| The 3B judge answered `"passed"` instead of a verdict | A bigger judge, `qwen2.5:7b` |

```yaml
agents:
  - id: qwen
    use: chat_api
    config:
      base_url: "https://YOUR-TUNNEL-ADDRESS/v1"
      model: "qwen2.5:3b"
      local: true          # free, so the cost stays 0
      json_mode: true
      temperature: 0.3
limits:
  max_seconds: 1800
  max_steps: 40
  max_illegal: 5
```

## Part A: models on Colab, AgentPlay on your computer

This is the setup that was tested end to end. Live watching works because AgentPlay runs on your
computer.

1. Open the notebook in Colab and choose **Runtime → Change runtime type → T4 GPU**.
2. Run part A: it installs Ollama, downloads `qwen2.5:3b`, `llama3.2:3b` and the judge
   `qwen2.5:7b`, and prints a temporary public address. Check that the address lists the three
   models.
3. On your computer:

    ```bash
    pip install -U agentplaykit
    agentplaykit example debate
    ```

    In `examples/debate/scenario-colab.yaml`, replace `https://YOUR-TUNNEL-ADDRESS` with the
    printed address (three places). Then check the file and play:

    ```bash
    agentplaykit check examples/debate/scenario-colab.yaml
    agentplaykit play examples/debate/scenario-colab.yaml --live
    ```

    ```text
    ok: im-better-than-you (world debate_world.py:Debate; agents qwen, llama)
    ```

!!! warning "The address is public"
    Anyone who has it can use your models while the notebook runs. Don't share it, and
    disconnect the runtime when you're done.

## Part B: everything inside Colab

The `transformers` agent loads the models into the notebook's own Python process: no Ollama and
no tunnel. Run part B of the notebook. It installs
`agentplaykit[hf]`, downloads the world and `scenario-transformers.yaml`, plays the debate, and shows
the replay inside the notebook.

`meta-llama/Llama-3.2-3B-Instruct` is gated: accept its license on its Hugging Face page and add
your token as the Colab secret `HF_TOKEN`, or use an open model such as
`HuggingFaceTB/SmolLM2-1.7B-Instruct`. See [Inside AgentPlay, with transformers](../guides/small-models.md#inside-agentplay-with-transformers).

## Part C: on your own computer

With [Ollama](https://ollama.com) installed:

```bash
ollama pull qwen2.5:3b
ollama pull llama3.2:3b
agentplaykit example debate
agentplaykit play examples/debate/scenario.yaml --live
```

## Reading the results

- Each turn of the replay shows the argument as the move. A rejected reply shows a red
  "rejected:" line with the reason, which is the first place to look when a model forfeits.
- `finished: draw` is the normal end: the world names no winner. The judge's verdict follows,
  when one is configured.
- `forfeit` means one model sent too many bad replies in a row; the other model wins. See
  the table above for the settings that prevent it.

## Make your own debate

Change only `topic` and `sides`:

```yaml
    topic: "Is tic-tac-toe a game of skill?"
    sides:
      qwen: "Argue YES."
      llama: "Argue NO."
```

To change how the debate itself works, edit `examples/debate/debate_world.py`. The
[Write a world](write-a-world.md) tutorial explains each method.
