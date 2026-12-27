# Step 9 proposal: agent loop

Do not build this until it is approved. This note is the plan only.

Step 9 is the thin custom agent loop. It uses the Step 8 task runner and tools. It can run against the script model with no GPU. The llama.cpp HTTP client is written in this step, but it is not started until a GPU box exists.

The model still cannot mark a task done. Only `claim_done` plus the runner's own tests can do that.

## 1. Loop

One step is:

1. Check caps. If a cap is hit, end the run.
2. `begin_step(task_id)`.
3. Build the prompt. Mark `prompt_built`.
4. Call the model. Mark `request_sent`, then `first_token` and `last_token` when those moments are known.
5. Parse one tool call from the reply.
6. Run that call through `TaskRunner.dispatch`, which uses `harness/tools.py`. Mark `tool_start` and `tool_end`.
7. Append the tool result to history.
8. Write `model_call` with role `builder`.
9. `end_step`.

Then repeat.

The loop stops when:

- every task is `verified_done` → `end_reason=completed`
- a cap is hit → `hour_cap` or `dollar_cap`
- the loop detector gives up → `gave_up`
- the process is killed or errors → `killed` or `error`

`claim_done` that fails stays on the same task. The result `failed_try ...` goes back to the model as the tool result.

Every step is logged through `RunLog`. Tool calls themselves already write `tool_call` rows inside the tools.

For the script model, `first_token` and `last_token` are marked at the same moment as the reply, because there is no stream.

## 2. Model interface

One small class:

```python
class Model:
    def complete(self, messages: list[dict]) -> ModelReply:
        ...
```

`ModelReply` holds the raw text, token counts, timings, and cost.

Two implementations:

1. **Script model.** Wrap the existing `harness/script_model.py`. `complete()` ignores the message text and returns the next scripted tool call as the strict JSON below. When the script ends, it returns a `claim_done` or a fixed stop reply. Cost is 0.
2. **llama.cpp HTTP client.** OpenAI-compatible `POST /v1/chat/completions` against the local server. Built in this step. Not run until a GPU exists. The API key for a later strong model stays in a root-only file or the root process env, never in the pocket env.

### Strict tool-call format

The model must reply with one JSON object and nothing else:

```json
{"tool": "edit", "args": {"path": "main/main.c", "old": "Pocket OS", "new": "Hello"}}
```

Rules:

- `tool` is one of: `read_file`, `write_file`, `edit`, `list_dir`, `bash`, `docs_search`, `build`, `run_tests`, `look`, `tap`, `send_serial`, `claim_done`
- `args` is an object
- `claim_done` uses `"args": {}`
- no markdown fence, no extra prose

### Malformed reply

A reply is malformed if it is not JSON, has extra text around the JSON, names an unknown tool, or has `args` that are not an object.

On the first malformed reply in a step:

1. Do not run a tool.
2. Append a user message: `ERROR: reply was not one JSON tool call. Reply with exactly {"tool":"...","args":{...}}.`
3. Call the model one more time in the same step.

If the retry is also malformed:

- count the step as a bad step
- log the raw replies
- do not run a tool
- continue the loop

A bad step still counts toward caps and the loop detector.

## 3. Prompt

Each prompt has four parts, in this order:

1. system text
2. current task id and goal
3. current `LESSONS.md`
4. recent history: the last tool calls and results, or the compaction summary plus the calls after it

### Full system prompt draft

```
You are the builder for Pocket OS firmware.

Rules:
- You may write only in workspace/.
- You may read other files on the box, except exam/.
- You may not edit hal/, harness/, specs/, or the task tests.
- LESSONS.md is capped at 2,000 words.
- Reply with exactly one JSON object and nothing else:
  {"tool": "<name>", "args": { ... }}
- Do not wrap the JSON in markdown.
- You cannot mark a task done yourself. Call claim_done when you believe the task is finished. The runner will run that task's tests. If the tests fail, the task stays open.

Tools:
- read_file {"path": "..."}
- write_file {"path": "...", "text": "..."}
- edit {"path": "...", "old": "...", "new": "..."}
- list_dir {"path": "..."}
- bash {"command": "..."}
- docs_search {"pattern": "..."}
- build {}
- run_tests {"task_id": "..."}
- look {}
- tap {"x": 0, "y": 0}
- send_serial {"line": "..."}
- claim_done {}

Done rule:
- claim_done asks the runner to test the current task.
- If every test passes, the task is verified_done and the next task starts.
- If any test fails, the result is failed_try. Keep working. A done claim while tests are red is a failed try.
```

The current task goal and `LESSONS.md` are added after this system text, as separate user messages.

## 4. Compaction

Threshold: when the prompt would pass 70% of `context_tokens`, compact before the next model call.

The harness writes the summary. The builder model does not. The format is fixed, and the runner already knows the facts:

```
current_task: <id>
current_goal: <goal>
next_task: <id or none>
blockers: <last tool error, failed_try detail, or none>
last_test_result: <PASS/FAIL and task id, or none>
lessons_words: <count>
```

Then history is replaced with that summary. Later tool calls append after it.

The summary is logged with `log.compaction(...)`, including `tokens_before` and `tokens_after`.

`LESSONS.md` is re-read after compaction, so notes the model wrote are not lost.

## 5. Loop detector

After each step, the detector checks two patterns:

1. **Same call, same result.** The same tool name, same args, and same result appear `N=3` times in a row.
2. **No file change.** `M=8` steps in a row make no change under `workspace/`. A step that only reads, searches, or repeats a failed edit counts as no change.

On a hit:

- `log.loop_hit(kind, step_id=..., detail=...)`
- inject a nudge user message: `You are repeating yourself. Change the firmware, or run_tests, or claim_done.`

`kind` is `same_call` or `no_file_change`.

After `K=3` loop hits in the same task:

- if `escalation_allowed=1` and a strong model is configured, log `escalation` and hand the task to the strong model
- otherwise mark the task `gave_up` and end the run with `end_reason=gave_up`

Step 9 tests use the script model, `escalation_allowed=0`, so a loop ends in `gave_up`. The strong-model call itself waits until that model exists. The detector and the escalate-or-give-up branch are still built now.

## 6. Caps

Checked at the start of every step, before the model call.

- **Hour cap.** Wall time since `run.started_at` compared with `hour_cap` hours. If over, `end_run("hour_cap")`.
- **Dollar cap.** Rental cost plus API cost. Rental is `box_hourly_microdollars` times wall hours. API cost is the sum of `model_calls.cost_microdollars`. If the total is over `dollar_cap`, `end_run("dollar_cap")`.

The script model adds 0 API cost, so a dollar-cap test can set a tiny `dollar_cap` and a non-zero hourly rental, or a fake cost on the script reply. The proposal uses a tiny `hour_cap` for the hour test, and a tiny `dollar_cap` with a fake script-model cost for the dollar test.

When a cap ends the run, the loop stops QEMU, closes the runner, and does not start another step.

## 7. Tests with the script model

These run in `test-harness.yml`. No GPU. No llama.cpp. Build and tests can be faked, same as the Step 8 unit tests, except the label-hello script must actually edit `workspace/main/main.c`.

1. **Solves label-hello.** Script reads `main/main.c`, edits `Pocket OS` to `Hello`, calls `claim_done`. Fake tests pass only if the file contains `Hello`. Expect `verified_done`.
2. **Loops.** Script repeats the same `read_file` with the same result. Expect `loop_hit` rows, a nudge in the history, then `gave_up`.
3. **Claims done with red tests.** Script calls `claim_done` while fake tests fail. Expect `failed_try`. The task stays open.
4. **Hits a cap.** One run with a tiny `hour_cap`. One run with a tiny `dollar_cap` and a fake per-call cost. Expect `end_reason` `hour_cap` or `dollar_cap`.

Also keep a parser test: a malformed reply gets one retry; a second malformed reply is a bad step and runs no tool.

## Files that would change after approval

- `harness/agent_loop.py` (new)
- `harness/model.py` (new: interface, script adapter, llama.cpp client)
- `harness/prompt.py` (new)
- `harness/script_model.py` (`complete()` adapter)
- `harness/tests/test_agent_loop.py` (new)
- `.github/workflows/test-harness.yml`
- `docker/Dockerfile` (import check for the new modules)
- `README.md` (one line)
- `DECISIONS.md` (Step 9 note)

## Out of scope

- Running llama.cpp or loading GGUF / mmproj
- Eyes tool
- Exam runner
- Real strong-model API calls
- Changing the Step 8 tools, sandbox, or qemu-hello

## Risk

The llama.cpp client can be written and imported without a server. A live completion waits for a GPU.

The label-hello script test should fake `build` and `run_tests` so GitHub unit tests stay fast. The image workflow does not need a new QEMU check for the loop itself.
