# Control Center

`opensky start` runs the brain and opens the Control Center at `http://127.0.0.1:8777`. The link signs you in once; press Enter in the terminal for a new one. `opensky serve --center` does the same without opening a browser.

Without a client it shows what OpenSky would do (macOS and Windows; on Linux the brain cannot see the screen by itself). With one client connected, it runs tasks there, in the client's modes.

## Approvals

OpenSky asks before sending, deleting, paying, entering a password, closing an app, or typing where it cannot tell the field. The question shows the screen around the target with the spot marked. No answer in 60 seconds is no.

The page answers for the Windows and Linux clients. The Mac app keeps its own confirmation.

## Workflows

One step per line, written like a request. `{month}` is a blank you fill in on each run.

- Every step is a normal task: planned on the live screen, checked, with the same confirmations, rules and limits.
- A step that fails is tried again (0 to 3 times). Then the run stops, and **Continue** picks up at that step. A step you stopped, a blocked app, a limit or a question is never retried.
- A schedule runs at a time on chosen days, in local time. It needs OpenSky open, one client connected and nothing running. If it cannot start within 15 minutes it is skipped and listed with the reason; it never runs late.
- Nobody there to approve? The answer is no, and the run stops at that step.

```bash
opensky workflows                       # list
opensky workflows run "Monthly report" --set month=May
opensky workflows export > mine.json    # and: import mine.json
```

Other agents can use `opensky_workflows` and `opensky_run_workflow` over MCP.

## Permissions

| Rule | Effect |
|---|---|
| Normal | The safety gate decides |
| Ask every time | Each click, key and typed line waits for your yes, also with confirmations turned off |
| Blocked | No action, and screen frames are dropped before any model, MCP caller or Live session sees them while the app is in front |

Names match without case or `.app`/`.exe`. On Windows use the program name, such as `chrome` or `WINWORD`. Once you have any rule and OpenSky cannot tell which app is in front (Linux, full screen), it asks for every action.

Limits to know: a blocked app's window that is visible *behind* the app in front is still in a full-screen picture; use `--private APP` to share one app only. The client reports app switches a moment after they happen, so one frame may pass at the switch.

## Memory

Up to 50 facts, added by you on the page, with `opensky memory add`, or by saying "remember that ...". A model cannot add one, so text on a web page cannot plant a lasting instruction. With each task the model gets your facts and the result of up to two similar earlier tasks, and those only if the same model vendor ran them. `recall = false` turns this off. The Mac app has its own Memory, which is used instead.

## Settings

Saved in `~/.opensky/settings.json`. A config file, an environment variable or a command-line flag wins, and the page says which.

| Key | Default | |
|---|---|---|
| `provider` | `openrouter:google/gemini-3.1-flash-lite` | The model, as `vendor:model` |
| `fallback_providers` | none | Up to 5, tried in order. Each is a company that may receive your screen |
| `decider` | `openai:gpt-6-luna` | Judges risk. `local` works offline |
| `max_task_tokens`, `max_daily_tokens` | 0 (none) | Checked before each turn. Only what the model provider reports; safety checker calls are not counted |
| `recall` | on | See Memory |
| `stt_language` | detect | Such as `en` or `ur` |
| `record_runs` | on | Config file only: history and audit log |

Keys stay in environment variables. The page shows whether one is found, never its value.

The page cannot turn off confirmations or allow Drive mode.

## What is stored

`~/.opensky/opensky.db`, readable by you only: task titles and results, workflows, facts, and the audit log. History and audit entries older than 90 days are removed at start. Typed text is stored as its length. Task titles and workflow steps are stored as you wrote them, so do not put passwords in them; things that look like keys are refused or scrubbed.

`opensky audit --verify` checks the chain of hashes. It shows edits, deletions and cut-off ends. It cannot stop someone with full access to your account from rewriting the whole log.
