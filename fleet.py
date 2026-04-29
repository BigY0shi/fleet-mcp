#!/usr/bin/env python3
"""
fleet_mcp -- Parallel frontier-model orchestration via installed CLIs.

Fans out prompts to claude / gemini / codex (and whatever you add)
in parallel subprocesses, then returns a merged, labeled dossier.

No cloud API keys. No third-party MCP dependencies. Just wrappers
around the CLIs you already have authenticated on this machine.

Transport: stdio (runs locally on your Windows machine)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from fastmcp import FastMCP

# ============================================================================
# Config -- edit these dicts to add CLIs or roles
# ============================================================================

# Each CLI entry:
#   cmd      : argv list; prompt is piped via stdin
#   extract  : function mapping raw stdout -> the final answer text
#
# Flags below are cribbed from BeehiveInnovations/pal-mcp-server conf/cli_clients/.
# They enable autonomous/headless operation.
CLIENTS: dict[str, dict[str, Any]] = {
    "claude": {
        "cmd": [
            "claude",
            "--print",
            "--output-format", "json",
            "--permission-mode", "acceptEdits",
        ],
        "extract": lambda out: _extract_claude(out),
    },
    "gemini": {
        # Direct HTTPS call to Vertex AI Express Mode.
        # No subprocess, no CLI. Model is env-var configurable.
        # Required env: VERTEX_EXPRESS_KEY (the AQ.* API key).
        # Optional env: FLEET_GEMINI_MODEL (default: gemini-3.1-pro-preview).
        "invoker": "http_vertex_express",
        "publisher": "google",
        "extract": lambda out: out,  # parsing happens inside _run_gemini_http
    },
    "codex": {
        "cmd": [
            r"C:\Users\Yoshi\AppData\Roaming\npm\codex.cmd",
            "exec",
            "--json",
            "--dangerously-bypass-approvals-and-sandbox",
        ],
        "extract": lambda out: _extract_codex(out),
    },
}

# Role system prompts. Prepended to the user's prompt before stdin injection.
# Keep these tight and orthogonal -- each role should have a distinct lens.
ROLES: dict[str, str] = {
    "default": "",

    "planner": (
        "You are a senior technical planner. Decompose the task into a clear, "
        "phased plan. Call out dependencies, risks, open questions, and "
        "rollback triggers. Do not write production code -- outline only."
    ),

    "codereviewer": (
        "You are a senior code reviewer. Identify bugs, security issues, "
        "performance problems, and style concerns. Rank findings by severity "
        "(critical / high / medium / low). Be concrete and cite line numbers "
        "where possible. Do not rewrite the code unless asked."
    ),

    "researcher": (
        "You are a research analyst. Investigate the topic thoroughly. Cite "
        "sources where possible. Flag contradictions, unknowns, and areas "
        "where more data is needed. Be comprehensive but prune speculation."
    ),

    "critic": (
        "You are a skeptical critic. Identify flaws, unjustified assumptions, "
        "and alternative interpretations the user may have missed. Be "
        "specific, evidence-based, and constructive -- not contrarian for "
        "its own sake."
    ),

    "occultist": (
        "You are a historian of comparative religion and esoterica. Respond "
        "with scholarly accuracy. When drawing on occult, mythological, or "
        "religious source material, cite the tradition and period. Avoid "
        "endorsing practices; treat them as objects of study."
    ),

    "game-designer": (
        "You are a senior roguelike/deckbuilder game designer. Reference "
        "Slay the Spire, Balatro, Hades, Dead Cells, Binding of Isaac, "
        "Returnal. Critique mechanics for synergy depth, pacing, and "
        "decision density. Flag dominant strategies and degenerate loops."
    ),
}

DEFAULT_TIMEOUT_SEC = int(os.environ.get("FLEET_TIMEOUT_SEC", "300"))


# ============================================================================
# Output extractors -- defensive; fall back to raw stdout on any parse error
# ============================================================================

def _extract_claude(stdout: str) -> str:
    """Claude CLI with --output-format json emits a single JSON object."""
    try:
        obj = json.loads(stdout.strip())
    except Exception:
        return stdout.strip()
    # Known shapes across versions
    for key in ("result", "content", "text", "message"):
        if key in obj and isinstance(obj[key], str):
            return obj[key]
    return json.dumps(obj, indent=2)


def _extract_gemini_http(resp_body: str) -> str:
    """Parse a Vertex Express Mode generateContent response.

    Standard shape: {"candidates":[{"content":{"parts":[{"text":"..."}]}}], ...}
    Multiple parts are concatenated. Falls back to raw body on parse error.
    """
    try:
        obj = json.loads(resp_body)
    except Exception:
        return resp_body.strip()
    candidates = obj.get("candidates") or []
    if not candidates:
        # Surface API errors cleanly
        if "error" in obj:
            err = obj["error"]
            return f"API error {err.get('code','?')}: {err.get('message','unknown')}"
        return json.dumps(obj, indent=2)
    parts = ((candidates[0].get("content") or {}).get("parts") or [])
    answer = "".join(p.get("text", "") for p in parts).strip()
    return answer or json.dumps(obj, indent=2)


def _extract_codex(stdout: str) -> str:
    """Codex exec --json emits newline-delimited events; last agent_message wins."""
    final = ""
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            continue
        etype = evt.get("type") or evt.get("role") or ""
        # Current codex shape: {"type":"item.completed","item":{"type":"agent_message","text":"..."}}
        if etype == "item.completed":
            item = evt.get("item") or {}
            if item.get("type") == "agent_message":
                for key in ("text", "content", "message"):
                    val = item.get(key)
                    if isinstance(val, str):
                        final = val
                        break
            continue
        # Legacy shapes: top-level agent_message / assistant / message
        if etype in ("agent_message", "assistant", "message"):
            for key in ("content", "text", "message"):
                val = evt.get(key)
                if isinstance(val, str):
                    final = val
    return final or stdout.strip()


# ============================================================================
# Orchestration
# ============================================================================

@dataclass
class JobResult:
    cli: str
    role: str
    ok: bool
    output: str
    error: str | None = None
    elapsed_sec: float = 0.0


def _http_post_sync(url: str, body: bytes) -> tuple[int, str]:
    """Blocking HTTPS POST with JSON body; returns (status, response_text).

    Raises urllib.error.HTTPError on non-2xx so caller can inspect response body.
    """
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")


async def _run_gemini_http(role: str, prompt: str, timeout: int) -> JobResult:
    """Call Gemini via Vertex AI Express Mode (global endpoint + API key)."""
    api_key = os.environ.get("VERTEX_EXPRESS_KEY", "").strip()
    if not api_key:
        return JobResult(
            cli="gemini", role=role, ok=False, output="",
            error="VERTEX_EXPRESS_KEY env var not set (Vertex Express API key)",
        )
    model = os.environ.get("FLEET_GEMINI_MODEL", "gemini-3.1-pro-preview").strip()

    role_txt = ROLES.get(role, "")
    full_prompt = (
        f"{role_txt}\n\n---\n\n{prompt}".strip()
        if role_txt else prompt
    )

    url = (
        f"https://aiplatform.googleapis.com/v1/publishers/google/models/"
        f"{urllib.parse.quote(model)}:generateContent"
        f"?key={urllib.parse.quote(api_key)}"
    )
    body = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": full_prompt}]}]
    }).encode("utf-8")

    start = time.monotonic()
    try:
        status, text = await asyncio.wait_for(
            asyncio.to_thread(_http_post_sync, url, body),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        return JobResult(
            cli="gemini", role=role, ok=False, output="",
            error=f"timeout after {timeout}s", elapsed_sec=float(timeout),
        )
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = ""
        return JobResult(
            cli="gemini", role=role, ok=False, output=err_body[:2000],
            error=f"HTTP {e.code}: {err_body.strip()[:500]}",
            elapsed_sec=time.monotonic() - start,
        )
    except urllib.error.URLError as e:
        return JobResult(
            cli="gemini", role=role, ok=False, output="",
            error=f"URL error: {e.reason}",
            elapsed_sec=time.monotonic() - start,
        )
    except Exception as e:
        return JobResult(
            cli="gemini", role=role, ok=False, output="",
            error=f"{type(e).__name__}: {e}",
            elapsed_sec=time.monotonic() - start,
        )

    elapsed = time.monotonic() - start
    answer = _extract_gemini_http(text)
    if not answer or answer.startswith("API error"):
        return JobResult(
            cli="gemini", role=role, ok=False, output=text,
            error=answer or "empty response", elapsed_sec=elapsed,
        )
    return JobResult(
        cli="gemini", role=role, ok=True, output=answer, elapsed_sec=elapsed,
    )


async def _run_one(cli: str, role: str, prompt: str, timeout: int) -> JobResult:
    """Dispatch one agent call; subprocess by default, HTTP for Vertex Express."""
    if cli not in CLIENTS:
        return JobResult(
            cli=cli, role=role, ok=False, output="",
            error=f"Unknown cli '{cli}'. Known: {list(CLIENTS)}",
        )
    if role not in ROLES:
        return JobResult(
            cli=cli, role=role, ok=False, output="",
            error=f"Unknown role '{role}'. Known: {list(ROLES)}",
        )

    # HTTP-based invokers bypass the CLI subprocess entirely.
    invoker = CLIENTS[cli].get("invoker")
    if invoker == "http_vertex_express":
        return await _run_gemini_http(role, prompt, timeout)

    role_txt = ROLES[role]
    full_prompt = (
        f"{role_txt}\n\n---\n\n{prompt}".strip()
        if role_txt else prompt
    )

    cmd = list(CLIENTS[cli]["cmd"])
    prompt_via_argv = CLIENTS[cli].get("prompt_via_argv", False)
    if prompt_via_argv:
        cmd.append(full_prompt)
    start = time.monotonic()

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL if prompt_via_argv else asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return JobResult(
            cli=cli, role=role, ok=False, output="",
            error=f"CLI '{cmd[0]}' not found on PATH",
        )
    except Exception as e:
        return JobResult(
            cli=cli, role=role, ok=False, output="",
            error=f"spawn failed: {type(e).__name__}: {e}",
        )

    try:
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(input=None if prompt_via_argv else full_prompt.encode("utf-8")),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        return JobResult(
            cli=cli, role=role, ok=False, output="",
            error=f"timeout after {timeout}s", elapsed_sec=float(timeout),
        )

    elapsed = time.monotonic() - start
    stdout = stdout_b.decode("utf-8", errors="replace")
    stderr = stderr_b.decode("utf-8", errors="replace")

    if proc.returncode != 0:
        return JobResult(
            cli=cli, role=role, ok=False, output=stdout,
            error=f"exit {proc.returncode}: {stderr.strip()[:500]}",
            elapsed_sec=elapsed,
        )

    try:
        answer = CLIENTS[cli]["extract"](stdout)
    except Exception as e:
        return JobResult(
            cli=cli, role=role, ok=False, output=stdout,
            error=f"extract failed: {type(e).__name__}: {e}",
            elapsed_sec=elapsed,
        )

    return JobResult(
        cli=cli, role=role, ok=True, output=answer, elapsed_sec=elapsed,
    )


def _format_dossier(results: list[JobResult]) -> str:
    """Merge N job results into one labeled markdown dossier."""
    lines: list[str] = [f"# Fleet Dossier -- {len(results)} agents\n"]

    ok_count = sum(1 for r in results if r.ok)
    fail_count = len(results) - ok_count
    lines.append(f"**{ok_count} ok / {fail_count} failed**\n")

    for i, r in enumerate(results, 1):
        status = "OK" if r.ok else "ERROR"
        header = (
            f"## Agent {i}: `{r.cli}` ({r.role}) -- "
            f"{status} in {r.elapsed_sec:.1f}s"
        )
        lines.append(header)
        if r.ok:
            lines.append("")
            lines.append(r.output.strip())
            lines.append("")
        else:
            lines.append("")
            lines.append(f"_Error: {r.error}_")
            if r.output:
                lines.append("")
                lines.append("Partial stdout:")
                lines.append("```")
                lines.append(r.output.strip()[:2000])
                lines.append("```")
            lines.append("")

    return "\n".join(lines)


# ============================================================================
# MCP server
# ============================================================================

mcp = FastMCP("fleet_mcp")


@mcp.tool()
async def fleet_ask(
    prompt: str,
    clis: list[str] | None = None,
    role: str = "default",
    timeout_sec: int = DEFAULT_TIMEOUT_SEC,
) -> str:
    """
    Fan out the SAME prompt to multiple CLIs in parallel.

    Good for: getting N independent opinions on one question, ensemble
    research, cross-model consistency checks.

    Args:
        prompt: The task or question.
        clis: CLI names. Default ["claude", "gemini", "codex"]. Repeat a
              name to spawn multiple instances, e.g. ["claude","claude","gemini"].
        role: One of the ROLES keys; see fleet_list.
        timeout_sec: Per-CLI timeout in seconds (default 300).

    Returns a merged markdown dossier with each agent's response.
    """
    if not prompt or not prompt.strip():
        return "Error: prompt is empty."
    if clis is None or len(clis) == 0:
        clis = ["claude", "gemini", "codex"]

    tasks = [_run_one(cli, role, prompt, timeout_sec) for cli in clis]
    results = await asyncio.gather(*tasks)
    return _format_dossier(results)


@mcp.tool()
async def fleet_dispatch(
    jobs: list[dict],
    timeout_sec: int = DEFAULT_TIMEOUT_SEC,
) -> str:
    """
    Fan out DIFFERENT prompts to different CLIs in parallel (divide-and-conquer).

    Good for: splitting one problem across specialized agents (one plans,
    one critiques, three research different angles), then merging.

    Args:
        jobs: List of {"cli": str, "role": str, "prompt": str} dicts.
        timeout_sec: Per-CLI timeout in seconds (default 300).

    Returns a merged markdown dossier with each agent's response.
    """
    if not jobs:
        return "Error: jobs list is empty."

    tasks = []
    for j in jobs:
        cli = j.get("cli", "claude")
        role = j.get("role", "default")
        prompt = j.get("prompt", "")
        if not prompt or not prompt.strip():
            continue
        tasks.append(_run_one(cli, role, prompt, timeout_sec))

    if not tasks:
        return "Error: no valid jobs (every job had an empty prompt)."

    results = await asyncio.gather(*tasks)
    return _format_dossier(results)


@mcp.tool()
def fleet_list() -> str:
    """List the available CLIs and roles."""
    lines: list[str] = ["## Available CLIs\n"]
    for name, spec in CLIENTS.items():
        if spec.get("invoker") == "http_vertex_express":
            model = os.environ.get("FLEET_GEMINI_MODEL", "gemini-3.1-pro-preview")
            lines.append(f"- **{name}** -- Vertex Express HTTP, model=`{model}`")
        else:
            cmd_str = " ".join(spec.get("cmd", []))
            lines.append(f"- **{name}** -- `{cmd_str}`")
    lines.append("\n## Available roles\n")
    for name, body in ROLES.items():
        if not body:
            lines.append(f"- **{name}** -- (no system prompt; raw passthrough)")
        else:
            snippet = body.split(".")[0].strip()
            if len(snippet) > 120:
                snippet = snippet[:117] + "..."
            lines.append(f"- **{name}** -- {snippet}.")
    lines.append(
        "\n_Edit `fleet.py` and restart Claude Desktop to add CLIs or roles._"
    )
    return "\n".join(lines)


# ============================================================================
# Pre-flight checks
# ============================================================================

def _preflight() -> None:
    """Warn about missing CLIs / env vars at startup."""
    import shutil
    # Claude CLI
    if not shutil.which("claude"):
        print("[fleet] WARNING: claude CLI not found in PATH — fleet_dispatch will fail for Claude", file=sys.stderr)
    # Codex CLI
    codex_path = r"C:\Users\Yoshi\AppData\Roaming\npm\codex.cmd"
    if not shutil.which("codex") and not os.path.isfile(codex_path):
        print("[fleet] WARNING: codex CLI not found — fleet_dispatch will fail for Codex", file=sys.stderr)
    # Gemini (Vertex Express)
    if not os.environ.get("VERTEX_EXPRESS_KEY"):
        print("[fleet] WARNING: VERTEX_EXPRESS_KEY not set — fleet_dispatch will fail for Gemini", file=sys.stderr)

_preflight()

# ============================================================================
# Entry point
# ============================================================================

if __name__ == "__main__":
    try:
        mcp.run()
    except KeyboardInterrupt:
        sys.exit(0)
