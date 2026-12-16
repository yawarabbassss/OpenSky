# Roadmap

Only the first table exists today.

## Done in 0.3.0

Control Center, approvals with pictures, workflows with a schedule, app rules, audit log, memory, model fallback, token limits, clients that stay connected.

## P0: before a first release

| Item | Why | Effort | Risk |
|---|---|---|---|
| Run the Windows client on real PCs | The Windows capture and input code has only been type-checked. This is OpenSky's most promising platform | Large | Unknown bugs in capture and input |
| Build and test the Mac app as OpenSky | The rename and new colors were made without a Mac | Small | Build errors, permission prompts |
| Signing: update key, Windows certificate, Apple Developer ID | Without them systems warn, and updates stay off | Medium, paid | Losing a key |
| Settle the name | Another open-source desktop agent is already called Opensky | Small now, large later | Confusion, trademark |

## P1: most value next

| Item | What and how | Depends on |
|---|---|---|
| One-click Windows start | Tray icon that starts the brain and client together | Windows tests |
| Browser by structure | Read and act on pages through the browser's own protocol instead of pixels; same gate | A new tool type |
| Files without clicking | List, move and rename inside folders the user picks, with undo | Folder permissions |
| Record a workflow by doing it | Turn the audit log of a finished task into steps | Audit log (done) |
| Notify when an approval waits | Desktop notification; the page must be open today | Tray icon |
| Keys saved safely on Windows and Linux | Credential Manager, Secret Service. Only the Mac has this | - |

## P2: later

| Item | Note |
|---|---|
| Triggers (a file arrives, a webhook) | Needs signed webhooks and stricter default rights than a person's own task |
| Branches and loops in workflows | Only if plain steps prove too little |
| Wake word | On-device only; always-on listening is a privacy decision first |
| Voice in the Control Center | The brain already takes audio; the page would need the microphone |

## Decided against, for now

- **Several agents at once.** They would fight over one mouse and one screen. The brain allows one acting run on purpose.
- **Built-in Gmail, Slack, Notion and GitHub connectors.** Other agents have them and can call OpenSky over MCP; copying them adds secrets to guard and little value.
- **A shell tool.** The gate blocks dangerous typed commands on purpose. A safe version needs a real sandbox.
- **A drag-and-drop workflow builder.** Plain lines are faster to write and easier to review.
