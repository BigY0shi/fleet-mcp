<p align="center">
  <strong>Fleet MCP</strong><br>
  <em>Ask one question. Get answers from every frontier model. In parallel.</em>
</p>

<p align="center">
  <a href="#quick-start">Quick Start</a> &middot;
  <a href="#tools">Tools</a> &middot;
  <a href="#roles">Roles</a> &middot;
  <a href="#extending">Extending</a> &middot;
  <a href="#license">License</a>
</p>

---

Fleet is an [MCP](https://modelcontextprotocol.io/) server that fans out prompts to **Claude**, **Gemini**, and **Codex** in parallel, then returns a single merged dossier with every model's response labeled, timed, and ready to compare.

No cloud API keys needed for CLI-based models. If you can run `claude` or `codex` in your terminal, Fleet can orchestrate them. Gemini connects via Vertex AI Express over HTTP — just add an API key.

### Why Fleet?

- **Ensemble answers** — get 3 independent takes on the same question and triangulate
- **Divide and conquer** — split a complex problem across specialized agents (one plans, one critiques, one researches) and merge the results
- **Cross-model sanity checks** — if Claude, Gemini, and Codex all agree, you're probably on solid ground
- **Single file, zero config** — one Python file, stdio transport, works with any MCP client

---

## Quick Start

### Prerequisites

- Python 3.10+
- [FastMCP](https://pypi.org/project/fastmcp/) (`pip install fastmcp`)
- At least one of the following:

| Model | How Fleet connects | Setup |
|-------|-------------------|-------|
| **Claude** | CLI subprocess | Install [Claude Code](https://docs.anthropic.com/en/docs/claude-code), run `claude` once to authenticate |
| **Gemini** | HTTP (Vertex AI Express) | Get an API key from [Google AI Studio](https://aistudio.google.com/apikey) |
| **Codex** | CLI subprocess | Install via `npm install -g @openai/codex`, authenticate with OpenAI |

### Install

```bash
git clone https://github.com/BigY0shi/fleet-mcp.git
cd fleet-mcp
pip install -r requirements.txt
```

### Add to Claude Code

Add the following to your `~/.claude.json`:

```json
{
  "mcpServers": {
    "fleet": {
      "type": "stdio",
      "command": "python",
      "args": ["C:/path/to/fleet-mcp/fleet.py"],
      "env": {
        "VERTEX_EXPRESS_KEY": "your-api-key-here"
      }
    }
  }
}
```

Restart Claude Code. You should see `fleet_ask`, `fleet_dispatch`, and `fleet_list` in your available tools.

### Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `VERTEX_EXPRESS_KEY` | For Gemini | — | Vertex AI Express API key |
| `FLEET_GEMINI_MODEL` | No | `gemini-3.1-pro-preview` | Which Gemini model to call |
| `FLEET_TIMEOUT_SEC` | No | `300` | Per-agent timeout in seconds |

---

## Tools

Fleet exposes three MCP tools:

### `fleet_ask` — Ensemble Mode

Send the **same prompt** to multiple models in parallel. Every model gets the same question; you get back a dossier comparing their answers.

```
prompt:   "What are the trade-offs between JWTs and session cookies for auth?"
clis:     ["claude", "gemini", "codex"]
role:     "researcher"
```

**Good for:** getting independent opinions, literature reviews, fact-checking, brainstorming where diversity of thought matters.

**Tip:** You can repeat a CLI name to spawn multiple instances of the same model — e.g., `["claude", "claude", "claude"]` gives you three independent Claude responses.

### `fleet_dispatch` — Divide-and-Conquer Mode

Send **different prompts** to different models, each with a different role. One agent plans, another critiques, a third researches — all in parallel.

```
jobs: [
  {"cli": "claude",  "role": "planner",      "prompt": "Design the migration strategy for..."},
  {"cli": "gemini",  "role": "critic",        "prompt": "What could go wrong with this approach..."},
  {"cli": "codex",   "role": "codereviewer",  "prompt": "Review this implementation for..."}
]
```

**Good for:** complex tasks that benefit from multiple perspectives, code review + planning combos, research from different angles.

### `fleet_list`

Returns all available CLIs and roles. Useful for discovering what's configured.

---

## Roles

Every prompt can be prefixed with a **role** — a system prompt that gives the model a specific lens. Roles are orthogonal by design; each one brings a distinct perspective.

| Role | What it does |
|------|-------------|
| `default` | No system prompt — raw passthrough |
| `planner` | Decomposes tasks into phased plans with dependencies, risks, and rollback triggers |
| `codereviewer` | Finds bugs, security issues, and performance problems; ranks by severity |
| `researcher` | Thorough investigation with citations; flags contradictions and unknowns |
| `critic` | Identifies flaws, unjustified assumptions, and missed alternatives |
| `occultist` | Scholarly analysis of comparative religion, mythology, and esoterica |
| `game-designer` | Roguelike/deckbuilder design critique (Slay the Spire, Balatro, Hades, etc.) |

---

## How It Works

```
You (MCP client)
  |
  |  fleet_ask("Explain X", clis=["claude","gemini","codex"], role="researcher")
  v
Fleet MCP Server
  |
  +---> claude CLI (subprocess, stdin) -----> response
  +---> Gemini (HTTP POST, Vertex AI) ------> response
  +---> codex CLI (subprocess, stdin) ------> response
  |
  v
Merged Markdown Dossier
  # Fleet Dossier -- 3 agents
  ## Agent 1: claude (researcher) -- OK in 12.3s
  ## Agent 2: gemini (researcher) -- OK in 4.1s
  ## Agent 3: codex  (researcher) -- OK in 8.7s
```

1. Your MCP client calls `fleet_ask` or `fleet_dispatch`
2. Fleet spawns all agents in parallel (subprocesses for CLIs, HTTP for Gemini)
3. Each agent gets the prompt prefixed with its role's system prompt
4. Responses are collected, labeled with timing and status, and merged into a single markdown dossier
5. The dossier is returned to your client

Failed agents don't block the others — you'll see their error in the dossier alongside the successful responses.

---

## Extending

### Adding a new CLI

Add an entry to the `CLIENTS` dict in `fleet.py`:

```python
CLIENTS["my-model"] = {
    "cmd": ["my-cli", "--flag1", "--flag2"],
    "extract": lambda out: out.strip(),  # parse stdout into final answer
}
```

If your CLI takes the prompt as an argument instead of stdin, add `"prompt_via_argv": True`.

For HTTP-based models (no CLI), set `"invoker": "http_vertex_express"` and implement the HTTP logic — see the Gemini entry for a working example.

### Adding a new role

Add an entry to the `ROLES` dict:

```python
ROLES["security-auditor"] = (
    "You are a senior security engineer. Identify vulnerabilities, "
    "attack vectors, and compliance gaps. Classify findings by CVSS "
    "severity. Recommend mitigations with implementation priority."
)
```

Restart your MCP client after editing. That's it.

---

## Project Structure

```
fleet-mcp/
  fleet.py              # The MCP server (single file, all logic)
  fleet_bootstrap.py    # Pre-flight checks (CLI availability, env vars)
  requirements.txt      # Python dependencies (just fastmcp)
  .gitignore
  README.md
```

---

## Troubleshooting

**"CLI 'claude' not found on PATH"**
Make sure you can run `claude --version` in your terminal. If you installed Claude Code recently, you may need to restart your shell.

**"VERTEX_EXPRESS_KEY env var not set"**
Add your Vertex AI Express API key to the `env` block in your MCP server config (see [Quick Start](#quick-start)).

**"timeout after 300s"**
Some prompts take a while. Increase the timeout with `timeout_sec` in your tool call, or set `FLEET_TIMEOUT_SEC` globally.

**Codex not found**
The default config expects Codex at `C:\Users\...\npm\codex.cmd`. If yours is elsewhere, update the path in the `CLIENTS` dict, or ensure `codex` is in your PATH.

---

## License

MIT
