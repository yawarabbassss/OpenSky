# Changelog

## 0.3.0 (unreleased)

First OpenSky version.

### Added
- **Control Center**: a local web page for tasks, live screen, approvals, history, workflows, permissions, memory, audit log and settings.
- **Approvals for the Windows and Linux clients**, with a picture of the spot. They could only refuse before.
- **Workflows** with blanks, retries, continue, import and export, and a schedule.
- **App rules**: ask every time, or block. A blocked app's frames are dropped before any model sees them.
- **Audit log** with a hash chain, and a persistent run history.
- **Memory** for every platform, written only by the user.
- **Model fallback** and **token limits**.
- `--stay` for the Windows and Linux clients: stay connected and run task after task.
- Commands: `start`, `workflows`, `rules`, `memory`, `history`, `audit`, `about`. MCP tools: `opensky_workflows`, `opensky_run_workflow`.

### Safety
- A confirmation can never approve itself, and an approval too quick to have been read is ignored.
- The safety gate refuses to start another desktop agent with its checks off.

### Ports and folders
- Brain 8775, Control Center 8777, MCP over HTTP 8776. Data in `~/.opensky`.
