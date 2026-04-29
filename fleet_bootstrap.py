#!/usr/bin/env python3
"""
fleet_bootstrap.py — Pre-flight checks and launcher for the Fleet MCP stack.

Run this BEFORE the MCP servers start, or embed it in each server's startup.

Checks:
  1. Cursor IDE is running (launches if not)
  2. claude CLI is available (warns if not)
  3. codex CLI is available (warns if not)
  4. VERTEX_EXPRESS_KEY env var exists for Gemini (warns if not)

Can also be called as a module: python -c "from fleet_bootstrap import ensure_all; ensure_all()"
"""

import os
import shutil
import subprocess
import sys

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _is_running_windows(process_name: str) -> bool:
    """Check if a process is running on Windows."""
    try:
        result = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {process_name}"],
            capture_output=True, text=True, timeout=5,
        )
        return process_name.lower() in result.stdout.lower()
    except Exception:
        return False


def _launch_cursor() -> bool:
    """Launch Cursor IDE on Windows. Returns True if launched or already running."""
    if _is_running_windows("Cursor.exe"):
        return True
    # Try common Cursor install paths
    cursor_paths = [
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\cursor\Cursor.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\cursor\Cursor.exe"),
    ]
    for path in cursor_paths:
        if os.path.isfile(path):
            try:
                subprocess.Popen([path], shell=True)
                print(f"[fleet_bootstrap] Launched Cursor from {path}", file=sys.stderr)
                return True
            except Exception as e:
                print(f"[fleet_bootstrap] Failed to launch Cursor: {e}", file=sys.stderr)
    # Fallback: try PATH
    if shutil.which("cursor"):
        try:
            subprocess.Popen(["cursor"], shell=True)
            print("[fleet_bootstrap] Launched Cursor via PATH", file=sys.stderr)
            return True
        except Exception:
            pass
    print("[fleet_bootstrap] WARNING: Could not launch Cursor IDE", file=sys.stderr)
    return False


def _check_cli(name: str) -> bool:
    """Check if a CLI is available."""
    if shutil.which(name):
        return True
    # Also check Windows-specific paths
    if name == "codex":
        codex_path = r"C:\Users\Yoshi\AppData\Roaming\npm\codex.cmd"
        if os.path.isfile(codex_path):
            return True
    return False


def _check_env(name: str) -> bool:
    """Check if an environment variable is set."""
    return bool(os.environ.get(name))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def ensure_cursor() -> bool:
    """Ensure Cursor IDE is running, launch if not."""
    return _launch_cursor()


def ensure_cli(name: str) -> bool:
    """Check if a CLI is available. Returns True if found."""
    return _check_cli(name)


def ensure_all() -> dict:
    """Run all pre-flight checks. Returns a dict of results."""
    results = {}
    
    # Cursor
    results["cursor"] = ensure_cursor()
    
    # Claude CLI
    results["claude_cli"] = ensure_cli("claude")
    if not results["claude_cli"]:
        print("[fleet_bootstrap] WARNING: claude CLI not found — fleet_ask/fleet_dispatch will fail for Claude", file=sys.stderr)
    
    # Codex CLI
    results["codex_cli"] = ensure_cli("codex")
    if not results["codex_cli"]:
        print("[fleet_bootstrap] WARNING: codex CLI not found — fleet_ask/fleet_dispatch will fail for Codex", file=sys.stderr)
    
    # Gemini (HTTP, needs API key)
    results["vertex_express_key"] = _check_env("VERTEX_EXPRESS_KEY")
    if not results["vertex_express_key"]:
        print("[fleet_bootstrap] WARNING: VERTEX_EXPRESS_KEY not set — fleet_ask/fleet_dispatch will fail for Gemini", file=sys.stderr)
    
    # Summary
    ok = all(results.values())
    status = "ALL CLEAR" if ok else "SOME DEPS MISSING"
    print(f"[fleet_bootstrap] {status}: {results}", file=sys.stderr)
    return results


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    results = ensure_all()
    sys.exit(0 if all(results.values()) else 1)