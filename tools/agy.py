"""One Antigravity headless prompt. Strips API keys so the call stays on Google sign-in."""

from __future__ import annotations

import json
import os
import subprocess


def ask(system: str, user: str, model: str, timeout: int = 180) -> str:
    env = os.environ.copy()
    env.pop("GEMINI_API_KEY", None)
    env.pop("GOOGLE_API_KEY", None)
    binary = (env.get("GEMINI_CLI") or "agy").strip() or "agy"
    prompt = "\n\n".join(part.strip() for part in (system, user) if str(part or "").strip())
    try:
        proc = subprocess.run(
            [
                binary,
                "-p",
                prompt,
                "--model",
                model,
                "--output-format",
                "json",
                "--disable-slash-commands",
                "--print-timeout",
                f"{timeout}s",
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout + 20,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"agy not found ({binary}). Install Antigravity and sign in with Google.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"agy timed out after {timeout}s") from exc
    detail = "\n".join(part.strip() for part in (proc.stderr, proc.stdout) if part and part.strip())
    if proc.returncode != 0:
        if "not logged into antigravity" in detail.lower() or "not signed in" in detail.lower():
            raise RuntimeError("agy is not signed in. Run `agy` and choose Sign in with Google.")
        raise RuntimeError(detail or f"agy exit {proc.returncode}")
    line = ""
    for raw in (proc.stdout or "").splitlines():
        item = raw.strip()
        if item.startswith("{"):
            line = item
    try:
        payload = json.loads(line)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"agy JSON parse failed: {exc}\n{detail}") from exc
    if payload.get("error") or (payload.get("status") and payload.get("status") != "SUCCESS"):
        message = payload.get("error") or payload.get("response") or payload.get("status") or "agy failed"
        if isinstance(message, dict):
            message = message.get("message") or message
        raise RuntimeError(str(message))
    text = str(payload.get("response") or "").strip()
    if not text:
        raise RuntimeError(detail or "agy empty reply")
    return text
