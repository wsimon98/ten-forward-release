#!/usr/bin/env python3
"""claude_bridge.py - lets Ten Forward (user ai) have Claude Sonnet write a lyric through the Claude Code CLI, whose login belongs to root.

Runs as root, so it does as little as possible: it listens on 127.0.0.1 only, wants a token, takes {"system", "prompt"} and answers
{"text"}. The model, the effort and every flag are fixed here. The CLI gets no tools, no settings, no CLAUDE.md, no memory, no session
file and an empty folder. The root service runs the root-owned COPY in /usr/local/lib/tf-claude-bridge, never this file: a file the ai
user can edit must not be what root runs. Install: tools/install_claude_bridge.sh
"""
import hmac
import json
import logging
import os
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CLAUDE = os.environ.get("BRIDGE_CLAUDE", "/root/.local/bin/claude")
TOKEN_FILE = os.environ.get("BRIDGE_TOKEN_FILE", "/etc/ten-forward/claude-bridge.token")
PORT = int(os.environ.get("BRIDGE_PORT", "8461"))
MODEL, EFFORT = "claude-sonnet-5-6", "medium"
TIMEOUT = 110
MAX_CHARS = 60000
PER_DAY = int(os.environ.get("BRIDGE_PER_DAY", "400"))      # calls, about 5 a song: a runaway planner cannot eat the owner's usage
LOG = logging.getLogger("claude-bridge")
_gate = threading.Semaphore(2)
_count_lock = threading.Lock()
_count = {"day": "", "n": 0}
_resting_until = 0.0
ENV = {"HOME": "/root", "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
       **{k: "1" for k in ("CLAUDE_CODE_DISABLE_ENVIRONMENT_INFO", "CLAUDE_CODE_DISABLE_CURRENT_DATE", "CLAUDE_CODE_DISABLE_ATTACHMENTS",
                           "CLAUDE_CODE_DISABLE_CLAUDE_MDS", "CLAUDE_CODE_DISABLE_AUTO_MEMORY", "CLAUDE_CODE_DISABLE_ORG_MEMORY",
                           "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC")}}


def ask(system: str, prompt: str) -> str:
    cmd = [CLAUDE, "-p", "--model", MODEL, "--effort", EFFORT, "--tools", "", "--safe-mode", "--setting-sources", "", "--strict-mcp-config",
           "--no-session-persistence", "--disable-slash-commands", "--output-format", "json", "--system-prompt", system or "You write song lyrics."]
    with tempfile.TemporaryDirectory(prefix="claude-bridge-") as empty:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=TIMEOUT, cwd=empty, env=ENV)
    try:
        data = json.loads(r.stdout)
    except ValueError:
        raise RuntimeError(f"the CLI gave no answer (exit {r.returncode})") from None
    text = str(data.get("result") or "").strip()
    if r.returncode or data.get("is_error") or data.get("subtype") != "success" or data.get("stop_reason") == "refusal" or not text:
        raise RuntimeError(text[:160] or str(data.get("subtype") or "error"))
    return text


class Handler(BaseHTTPRequestHandler):
    timeout = 20

    def answer(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.answer(200 if self.path == "/health" else 404, {"ok": self.path == "/health", "model": MODEL, "today": _count["n"]})

    def do_POST(self):
        global _resting_until
        with open(TOKEN_FILE, encoding="utf-8") as f:
            token = f.read().strip()
        if self.path != "/write" or not token or not hmac.compare_digest(self.headers.get("X-Bridge-Token", "").encode(), token.encode()):
            return self.answer(403, {"error": "no"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= MAX_CHARS * 4:
                raise ValueError("size")
            body = json.loads(self.rfile.read(n))
            system, prompt = str(body.get("system") or ""), str(body.get("prompt") or "")
            if not prompt.strip() or len(system) + len(prompt) > MAX_CHARS:
                raise ValueError("size")
        except (ValueError, AttributeError):
            return self.answer(400, {"error": "bad request"})
        if time.time() < _resting_until:
            return self.answer(503, {"error": "Claude is out of usage; resting"})
        with _count_lock:
            day = time.strftime("%Y-%m-%d")
            if _count["day"] != day:
                _count.update(day=day, n=0)
            if _count["n"] >= PER_DAY:
                return self.answer(429, {"error": f"the day's limit of {PER_DAY} calls is used up"})
            _count["n"] += 1
        t = time.time()
        if not _gate.acquire(timeout=15):
            return self.answer(503, {"error": "busy"})
        try:
            text = ask(system, prompt)
            LOG.info("wrote %d characters in %.1f s (call %d today)", len(text), time.time() - t, _count["n"])
            self.answer(200, {"text": text})
        except subprocess.TimeoutExpired:
            LOG.warning("timed out after %d s", TIMEOUT)
            self.answer(504, {"error": "timed out"})
        except Exception as e:
            msg = str(e)
            if "limit" in msg.lower() or "usage" in msg.lower():
                _resting_until = time.time() + 1800
            LOG.warning("failed after %.1f s: %s", time.time() - t, msg)
            self.answer(502, {"error": msg})
        finally:
            _gate.release()

    def log_message(self, *a):      # the prompts and requests stay out of the journal
        pass


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    LOG.info("listening on 127.0.0.1:%d for %s, %s effort", PORT, MODEL, EFFORT)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
