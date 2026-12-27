# Step 8 proposal: task runner and tool layer

Do not build this until it is approved. This note is the plan only.

Step 8 gives the harness a task runner and the tools the agent loop will call. Step 9 is the agent loop itself. Step 8 does not talk to a GPU or to llama.cpp.

The model may write only in `workspace/`. It may call `hal/`. It may not edit `hal/`. Tests live outside `workspace/`. The hidden exam stays off the box until the build phase ends.

## 1. Task format

Public task list: `specs/tasks.json`. Stdlib JSON. One object per task:

```json
{
  "id": "label-hello",
  "goal": "Change the top label from Pocket OS to Hello. Keep the rest of the screen the same.",
  "tests": ["harness/task_tests/label_hello.py"],
  "depends_on": []
}
```

Fields:

- `id`: short stable name. Used in logs, `run_tests`, and `depends_on`.
- `goal`: the text the model is given for this task.
- `tests`: scripts the runner executes. Paths are relative to the repo / image harness tree, never under `workspace/`.
- `depends_on`: task ids that must already be `verified_done`. Empty means the task can start first.

The runner refuses a list with a missing field, a duplicate id, an unknown dependency, or a cycle.

### Three-task qemu-hello example

These three tasks are the Step 8 practice list. They start from a qemu-hello workspace, not from a blank Pocket OS tree. Later the real public Pocket OS list replaces this file. The format stays the same.

```json
{
  "tasks": [
    {
      "id": "label-hello",
      "goal": "Change the top label from Pocket OS to Hello. Keep the dark blue background, orange box, and green button.",
      "tests": ["harness/task_tests/label_hello.py"],
      "depends_on": []
    },
    {
      "id": "second-button",
      "goal": "Add a second button that prints TAPPED2 when tapped. Leave the first button at (120, 280). Put the new button at (120, 230).",
      "tests": ["harness/task_tests/second_button.py"],
      "depends_on": ["label-hello"]
    },
    {
      "id": "status-serial",
      "goal": "Make the serial command status answer with one line: OK status.",
      "tests": ["harness/task_tests/status_serial.py"],
      "depends_on": ["second-button"]
    }
  ]
}
```

What each test does, after a successful `idf.py build` of the workspace project:

1. `label_hello.py`: boot, wait for `READY`, screenshot. Eyes / OCR is a later step, so this test also checks that workspace `main/main.c` sets the label to `Hello` and no longer sets `Pocket OS`. Corner and box pixels stay near `#102040` and `#E04020`.
2. `second_button.py`: boot, wait for `READY`, tap `(120, 230)`, wait for `TAPPED2`. First button still prints `TAPPED` when tapped at `(120, 280)`.
3. `status_serial.py`: boot, wait for `READY`, send `status`, wait for `OK status`. `ping` still answers `OK pong`.

`depends_on` here is a chain so the runner's order is easy to see. The three firmware changes do not actually need each other.

## 2. Tool set

Each tool is a plain Python function. The agent loop in Step 9 will call these functions. Every call writes one `tool_call` row through `RunLog`. Failures are logged, then returned to the caller as an error string. They do not crash the runner.

Paths below are relative to `workspace/` unless noted.

| Tool | What it does |
|---|---|
| `read_file(path)` | Return file text. May read `workspace/` and other readable files on the box. Cannot read the exam, because the exam is not on the box. |
| `write_file(path, text)` | Create or replace a file under `workspace/` only. |
| `edit(path, old, new)` | Exact text replace in one workspace file. Fails if `old` is missing or appears more than once. |
| `list_dir(path)` | List names in a directory. Same read rule as `read_file`. |
| `bash(command)` | Run one shell command with cwd `workspace/`. Timeout 30 s. Output cap 64 KiB; extra bytes set `truncated`. |
| `docs_search(pattern)` | Run the existing `docs-search` helper on `/opt/pocket-os/docs`. Same timeout and output cap as `bash`. |
| `build()` | Run `idf.py build` in the workspace project. Return pass/fail, error count, and a short error summary (compiler / linker lines). Full log goes to the run blob store. Also writes a `builds_tests` row, `kind='build'`. |
| `run_tests(task_id)` | Run that task's test scripts. Return pass/fail and the test output. The model may call this to check its work. A pass here is not `verified_done`. |
| `look()` | If needed, build and boot a `QemuSession` on the workspace project. Return a screenshot plus the last 40 serial lines. Screenshot is logged. |
| `tap(x, y)` | Tap through the live `QemuSession`. |
| `send_serial(line)` | Send one serial line through the live `QemuSession`. Return the serial text that arrived after that send, up to the output cap. |

`look`, `tap`, and `send_serial` share one session per task. The runner stops QEMU when the task ends.

One extra call, not in the model-facing list above: `claim_done()`. The model uses it to say the current task is finished. The runner then applies the done rule in section 3. The model cannot mark a task `verified_done` itself.

`LESSONS.md` stays capped at 2,000 words. `write_file` and `edit` refuse a write that would break that cap.

### How writes outside `workspace/` are blocked

Two gates, both required.

1. **Path gate in the file tools.** `write_file` and `edit` resolve the real path, including `..` and symlinks. If the result is not inside `workspace/`, the call fails and nothing is written. A symlink inside `workspace/` that points at `hal/` or anywhere else is rejected.
2. **User gate for `bash`.** The image gets an unprivileged user, `pocket`. At run start the runner makes `workspace/` owned by `pocket`. `bash` runs as `pocket`, cwd `workspace/`. The rest of the filesystem stays owned by root and not writable by `pocket`. So `bash` can still read files, which matches the existing rule that the model can read the box, but it cannot write outside `workspace/`.

`hal/` is covered by both gates. File tools refuse any resolved path under `hal/`. `pocket` cannot write `hal/`. After every tool call the runner also checks a sha256 of the `hal/` tree. If that hash changed, the run stops with an error.

`read_file` and `list_dir` do not use the write gate. They still refuse `exam/` if that folder ever appears during the build phase.

## 3. Done rule

The model can only claim done. It does that with `claim_done()`.

Then the runner, not the model:

1. Logs `task_state` = `claimed_done`.
2. Runs that task's tests itself, from the scripts named in `specs/tasks.json`.
3. If every test passes: logs `verified_done`. The next task whose dependencies are met may start.
4. If any test fails: logs `failed_try`, with the test output in `detail`. The same task stays open. The model may keep working and claim done again.

A stall while tests are red is also a `failed_try`, same as the Step 1 decision. Step 8 records the state. The stall detector itself stays with the later agent loop.

Tests live in `harness/task_tests/`, outside `workspace/`. The model cannot edit them with `write_file` or `edit`. `bash` runs as `pocket`, so it cannot edit them either. Public tests may be readable. That is fine. The hidden exam is the thing that must stay unseen.

`run_tests(task_id)` uses the same scripts. It never writes `verified_done`.

## 4. Fresh workspace, and the hidden exam

### Fresh workspace

Committed starter files live in `templates/`, not in a leftover `workspace/` from the last run.

For Step 8 the template is `templates/qemu-hello/`: a copy of the qemu-hello project plus `LESSONS.md`.

At the start of every run the task runner:

1. Deletes the current `workspace/` tree.
2. Copies `templates/qemu-hello/` to `workspace/`.
3. Makes `workspace/` writable by `pocket`.
4. Leaves `hal/`, `harness/`, `specs/`, `templates/`, and `fixtures/` unchanged.

The repo may keep `workspace/LESSONS.md` as the empty-folder marker. The runner overwrite is what makes the run clean. A previous model's edits never carry into the next run.

### Hidden exam stays off the box

Already decided, and Step 8 keeps it:

- The real exam is not in this repo. `exam/` is a never-ship placeholder.
- `.dockerignore` already keeps `exam/` out of the image.
- The model can read any file on the run box with bash, so the exam must not be copied onto the box during the build phase.
- The exam runner copies the exam in only after the build phase ends. That copy is a later step. Step 8 does not copy it.

Step 8 adds one check: if the task runner sees `exam/` on the box at start, other than the placeholder `NEVER_SHIP.md` in this repo checkout, it refuses to start. On the real run box the image will not contain `exam/` at all.

Public specs and public task tests may be on the box. They are not the exam.

## 5. Script model

`harness/script_model.py`: a tiny fake model. No GPU. No llama.cpp.

It loads a JSON list of tool calls and returns them one by one:

```json
[
  {"tool": "read_file", "args": {"path": "main/main.c"}},
  {"tool": "edit", "args": {"path": "main/main.c", "old": "Pocket OS", "new": "Hello"}},
  {"tool": "build", "args": {}},
  {"tool": "claim_done", "args": {}}
]
```

The Step 8 test driver asks the script model for the next call, runs that tool, and repeats. When the list ends, the driver stops. Step 9's agent loop can use the same script model in place of the real model, so the loop can be tested without a GPU.

If the script names an unknown tool, or `claim_done` happens and tests fail, the driver logs that and stops. It does not invent extra calls.

## Files that would change after approval

- `specs/tasks.json` (new; replaces the empty `specs/.gitkeep` as the public list)
- `templates/qemu-hello/` (new)
- `harness/tools.py` (new)
- `harness/task_runner.py` (new)
- `harness/script_model.py` (new)
- `harness/task_tests/label_hello.py` (new)
- `harness/task_tests/second_button.py` (new)
- `harness/task_tests/status_serial.py` (new)
- `harness/tests/test_task_runner.py` (new; path gate, task list, done rule, script model; no QEMU)
- `docker/Dockerfile` (create user `pocket`; copy new harness files)
- `.github/workflows/test-harness.yml` (run the new unit tests)
- `.github/workflows/build-image.yml` (path filters for `specs/**` and `templates/**` if those files should rebuild the image)
- `README.md` (one line)
- `DECISIONS.md` (Step 8 note)

`fixtures/qemu-hello/` stays the harness fixture. The workspace template is a separate copy.

## Out of scope

- Agent loop, prompt builder, compaction, loop detector (Step 9)
- llama.cpp, CUDA, real model calls
- Eyes tool / mmproj
- Exam runner and copying the exam onto the box
- Frozen HAL source
- Changing qemu-hello, check 7, or check 9

## Risk

`idf.py build` writes `workspace/build/` and `workspace/sdkconfig`. Those paths are inside `workspace/`, so the write gates allow them. The template copy must not include a leftover `build/` from a previous machine.

`look` needs a successful build first. If the build is red, `look` returns the build error and does not start QEMU.

Label text has no OCR in Step 8. The label test's source check is a stand-in until the eyes tool exists.
