# Architecture

```mermaid
flowchart LR
    subgraph Clients
      M[macOS app, Swift]
      W[Windows and Linux, Rust]
    end
    CC[Control Center<br/>127.0.0.1:8777] --> H
    MCP[MCP clients, terminal] --> H
    M & W <-->|frames, commands<br/>127.0.0.1:8775| H
    subgraph Brain, Python
      H[Hub] --> S[Session]
      F[Workflow runner<br/>and schedule] --> S
      S --> P[Planner loop] --> G[Safety gate] --> S
      R[App rules] --> G & S
      D[Approval desk] <--> G
      DB[(opensky.db)] --- H
    end
    P <--> AI[Model, then fallbacks]
```

## The core

The planner writes one short command per line and each runs as it is written, through a gate that is code, not a prompt. Clients capture and act; the brain plans and decides. This is fast, easy to test and hard to talk around, so everything else is built around it.

## Around the core

| Part | File | Decision |
|---|---|---|
| Record | `store.py` | One SQLite file. The brain's task list was in memory and died with each connection |
| App rules | `policy.py`, `SafetyGate.app_rule` | Applied last in `ordered_verdict`, so they can only tighten, also with confirmations off. An unreadable file blocks |
| Blocked frames | `Session.media`, `Session.frames_held` | Dropped before the frame buffer: the planner, safety checker, Live mode and MCP are covered by one line. Reuses the "frames held" state clients already had |
| Approvals | `server/approvals.py` | The run that asks is suspended and posts nothing, so it cannot click its own Approve |
| Fallback | `Brain._next_model` | Only when no line of the turn was dispatched: a second model must never repeat a click |
| Limits | `budget.py` | Checked before a turn, written as it goes, so a crash does not hide spending |
| Workflows | `workflows.py` | Steps are ordinary tasks. No second execution path, so no second set of safety rules |
| Control Center | `center/` | Served by the brain. Plain HTML, CSS and JavaScript: no build step and no new dependency (Starlette and Uvicorn came with MCP) |

## Trust

- The Control Center's token comes from a one-time link, never written to disk. Host and Origin are checked, the content policy allows nothing from outside, and text is never inserted as HTML.
- While a task acts, the page accepts only Stop and answers. An agent steered to the page cannot change a rule, a fact or a workflow.
- Facts reach the planner fenced and marked as untrusted data, like screen text.
- MCP callers are never "the user": they cannot add facts, pick an unlisted model or grant Drive mode.
