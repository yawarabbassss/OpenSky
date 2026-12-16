<h1 align="center">OpenSky: open-source AI agent that controls your computer</h1>

<p align="center">
  <img src="docs/images/opensky-ai-desktop-agent.png" alt="OpenSky, an open-source AI computer-use agent for Windows, macOS and Linux, asking for approval before it clicks Send" width="920">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-1dbf73" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-0f3d2e" alt="Python 3.11 or later">
  <img src="https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-0f3d2e" alt="Windows, macOS and Linux">
  <img src="https://img.shields.io/badge/models-OpenAI%20%7C%20Claude%20%7C%20Gemini%20%7C%20Ollama-0f3d2e" alt="Works with OpenAI, Claude, Gemini and Ollama">
</p>

<p align="center"><b>Your AI. Your Desktop. Your Freedom.</b></p>

**OpenSky is a free, open-source AI desktop agent.** Tell it what to do in plain words, by typing or by voice. It looks at your screen, clicks and types in the apps you already use, checks the result, and asks before it sends, deletes or pays. Use it with OpenAI, Anthropic Claude, Google Gemini, OpenRouter, DeepSeek, or a local model through Ollama and LM Studio.

<p align="center">
  <img src="docs/images/opensky-demo.gif" alt="OpenSky writing an email, then waiting for approval before it clicks Send" width="800">
</p>

<p align="center"><sub>Screens on this page show sample data.</sub></p>

[Quick start](#quick-start) · [Features](#features) · [Use cases](#what-you-can-automate) · [Models](#supported-ai-models) · [Safety](#safety-and-privacy) · [FAQ](#faq) · [Docs](#documentation)

## Features

### AI computer use with approvals

OpenSky works through the screen, like a person, so it can use apps that have no API. Before a risky click it stops and shows you the exact spot.

<img src="docs/images/ai-agent-approval.png" alt="AI agent approval screen with the Send button marked and Approve, Decline and Stop buttons" width="820">

### Workflow automation in plain words

Write one step per line. Add blanks such as `{month}`, choose retries, and run it when you like or every Monday at 9:00. If a step fails, continue from that step.

<img src="docs/images/ai-workflow-automation.png" alt="AI workflow automation editor with plain-language steps, a month value and a weekly schedule" width="820">

### A control center for your AI agent

Run and stop tasks, watch the screen live, and see each action as it happens, in your browser and on your own computer.

<img src="docs/images/ai-agent-control-center.png" alt="OpenSky Control Center showing the live screen, current actions and recent tasks" width="820">

### App permissions and an audit log

Block an app, and no AI model sees the screen while it is in front. Or make OpenSky ask before every click there. Every action is recorded in a log that shows if someone changed it. Typed text is never stored.

<img src="docs/images/ai-agent-app-permissions.png" alt="Per-app permissions for an AI desktop agent, with a password manager blocked" width="820">

### And more

- **Voice control**, with speech recognition that can run fully on your computer
- **Memory you control**: only you can add facts, never the model
- **Backup models**: if one AI provider is down, the next takes over
- **Token limits** per task and per day
- **MCP server**, so Claude Code, Codex and Cursor can use your desktop through OpenSky
- **Four modes**: dry run, background (your pointer stays yours), drive, and guide, which shows you how
- **No telemetry**

## Quick start

You need Python 3.11 or later. The demo needs no API key and clicks nothing.

**Windows:** download the code and double-click `try-opensky.cmd`.

**macOS and Linux:**

```bash
git clone https://github.com/yawarabbassss/opensky && cd opensky
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/opensky start --provider fake:demo --decider local
```

**With a real AI model:**

```bash
export OPENAI_API_KEY=...        # Windows PowerShell: $env:OPENAI_API_KEY = "..."
opensky start --provider openai:gpt-6-luna
```

The Control Center opens in your browser. On its own it plans and shows what it would do. To let it act, connect a client (needs [Rust](https://rustup.rs), or the Xcode Command Line Tools on a Mac):

```bash
cargo run --manifest-path clients/Cargo.toml -p opensky-windows -- --stay --mode background   # Windows
cargo run --manifest-path clients/Cargo.toml -p opensky-linux -- --stay --mode background     # Linux
make app && open app/build/OpenSky.app                                                        # macOS
```

Press **Esc twice** to stop everything.

### Project status

Early version, installed from source. Linux (X11) is tested end to end. The Windows client and the Mac app are previews that still need testing on real machines. See the [roadmap](docs/ROADMAP.md).

## What you can automate

- **Reports**: filter a sheet, copy the total, draft the email
- **Data entry** between apps that do not talk to each other
- **Email and messages**: drafted for you, sent only after you approve
- **SEO and marketing checks**: collect numbers from dashboards into one document
- **Back-office routines**: the same ten clicks every Monday
- **Learning software**: guide mode points at the next button and explains it

## Supported AI models

| Provider | Example | API key |
|---|---|---|
| OpenAI | `openai:gpt-6-luna` | Yes |
| Anthropic Claude | `anthropic:claude-haiku-5-5` | Yes |
| Google Gemini | `gemini:gemini-3.1-flash-lite` | Yes |
| OpenRouter, Vercel AI Gateway, DeepSeek | `openrouter:<model>` | Yes |
| Ollama, LM Studio, vLLM | `ollama:<model>` | No, runs on your computer |
| ChatGPT plan | `chatgpt:` | No, through the Codex CLI |

The model must be able to read images.

## Safety and privacy

- Asks before sending, deleting, paying or entering a password. No answer means no.
- The safety checks are code, not only instructions to the AI, so a web page cannot switch them off.
- Your screen goes only to the AI provider you choose. With a local model, safety checker and speech model, nothing leaves your computer.
- API keys are read from your environment, or the Mac Keychain, and never written to logs.

Read the [security notes](SECURITY.md), including what OpenSky cannot protect you from.

## OpenSky and OpenAI Skydive

OpenSky is an open-source alternative for people who want their own choice of model and platform. As of December 2026:

| | OpenSky | OpenAI Skydive |
|---|---|---|
| Source | Open, MIT | Closed |
| Platforms | Windows, macOS and Linux (previews) | macOS |
| AI models | Your choice, also local | OpenAI |
| Cost | Free, plus your own model use | ChatGPT Pro or Business Premium |
| Speed and polish | Depends on your model; early version | Faster, and a finished product |
| Saved workflows and schedule | Yes | Not compared |

## FAQ

### What is an AI computer-use agent?
Software that lets an AI model see the screen and use the mouse and keyboard to finish a task, instead of only answering in a chat.

### Is OpenSky free?
Yes. It is free under the MIT License. You pay only your AI provider, or nothing with a local model.

### Does it work on Windows?
Yes, as a preview. The Control Center runs on Windows, and the client that clicks and types is built from source.

### Can I run it offline with a local LLM?
Yes. Use `ollama:<model>` with a vision model and `--decider local`. Nothing then leaves your computer.

### How is it different from RPA tools?
RPA scripts follow fixed positions and selectors. OpenSky reads the screen each time, so small layout changes usually do not break a workflow. It is also less predictable than a script, which is why it asks first.

### Can other AI agents use it?
Yes, over MCP: `claude mcp add opensky -- opensky mcp`.

## Documentation

[Control Center and workflows](docs/CONTROL_CENTER.md) · [Full reference](docs/REFERENCE.md) · [Architecture](docs/ARCHITECTURE.md) · [Roadmap](docs/ROADMAP.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

## Developer

OpenSky is developed by **[Yawar Abbas](https://yawarabbas.co)**, web/app developer and SEO, GEO and AEO specialist.

[Website](https://yawarabbas.co) · [GitHub](https://github.com/yawarabbassss) · [LinkedIn](https://linkedin.com/in/yawar-abbass) · [Instagram](https://instagram.com/yawarabbassss) · [Facebook](https://facebook.com/yawarabbassss) · [TikTok](https://tiktok.com/@yawarabbassss)

## License

[MIT](LICENSE). Use it, change it and sell what you build with it, as long as the copyright notices stay. Third-party notices are in [NOTICE](NOTICE).

Not affiliated with OpenAI, the OpenSky Network, or other projects named OpenSky.
