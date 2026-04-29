# Fleet MCP

Parallel frontier-model orchestration via MCP (Model Context Protocol).

Fan out prompts to **Claude**, **Gemini**, and **Codex** in parallel, then get back a merged, labeled dossier. No cloud API keys required for CLI-based models — just wrappers around the CLIs you already have authenticated on your machine.

## Features

- **Ensemble mode** (`fleet_ask`) — send the same prompt to multiple models, get N independent opinions
- **Divide-and-conquer mode** (`fleet_dispatch`) — send different prompts to different models with different roles
- **Role system** — built-in roles (planner, code reviewer, researcher, critic, and more) that prepend specialized system prompts
- **Gemini via HTTP** — calls Vertex AI Express directly, no CLI needed
- **Single-file, zero-config** — one Python file, stdio transport, works with any MCP client

## Quick Start

### Prerequisites

- Python 3.10+
- At least one of:
  - [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) (`claude`)
  - [OpenAI Codex CLI](https://github.com/openai/codex) (`codex`)
  - A [Vertex AI Express](https://cloud.google.com/vertex-ai) API key (for Gemini)

### Install

```bash
pip install fastmcp>=2.0.0
```

### Add to Claude Code

Add to your `~/.claude.json` (or `claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "fleet": {
      "type": "stdio",
      "command": "python",
      "args": ["path/to/fleet.py"],
      "env": {
        "VERTEX_EXPRESS_KEY": "your-vertex-express-api-key",
        "FLEET_GEMINI_MODEL": "gemini-3.1-pro-preview"
      }
    }
  }
}
```

### Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `VERTEX_EXPRESS_KEY` | For Gemini | Vertex AI Express API key |
| `FLEET_GEMINI_MODEL` | No | Gemini model name (default: `gemini-3.1-pro-preview`) |
| `FLEET_TIMEOUT_SEC` | No | Per-agent timeout in seconds (default: `300`) |

## Tools

### `fleet_ask`

Fan out the **same prompt** to multiple CLIs in parallel. Good for ensemble research, cross-model consistency checks, getting N independent opinions.

```
prompt: "What are the security implications of using JWT for session management?"
clis: ["claude", "gemini", "codex"]
role: "researcher"
```

### `fleet_dispatch`

Fan out **different prompts** to different CLIs in parallel (divide-and-conquer). Good for splitting a problem across specialized agents.

```
jobs: [
  {"cli": "claude", "role": "planner", "prompt": "Design the architecture for..."},
  {"cli": "gemini", "role": "critic", "prompt": "Review this approach for..."},
  {"cli": "codex", "role": "codereviewer", "prompt": "Audit this code for..."}
]
```

### `fleet_list`

List available CLIs and roles.

## Built-in Roles

| Role | Description |
|------|-------------|
| `default` | No system prompt — raw passthrough |
| `planner` | Senior technical planner — phased plans, risks, dependencies |
| `codereviewer` | Senior code reviewer — bugs, security, performance, style |
| `researcher` | Research analyst — thorough investigation with citations |
| `critic` | Skeptical critic — flaws, assumptions, alternative interpretations |
| `occultist` | Historian of comparative religion and esoterica |
| `game-designer` | Senior roguelike/deckbuilder game designer |

## How It Works

1. You call `fleet_ask` or `fleet_dispatch` from any MCP client
2. Fleet spawns parallel subprocesses (or HTTP calls for Gemini) for each agent
3. Each agent runs with its assigned role as a system prompt prefix
4. Results are collected, labeled, and merged into a single markdown dossier
5. The dossier is returned to your MCP client

## Adding CLIs or Roles

Edit the `CLIENTS` and `ROLES` dicts in `fleet.py` and restart your MCP client.

## License

MIT
