"""Model adapters. A "model spec" is `provider:name`, so any model on any platform plugs in:

  claude:claude-opus-5-5          Claude through the official `anthropic` package (pip install anthropic)
  openai:<model>                  any OpenAI-compatible endpoint (OpenAI, AI Pipe, OpenRouter, Gemini, Ollama, vLLM ...)
                                  set GAME_BASE_URL and GAME_API_KEY
  command:<program and args>      any command that reads the prompt on stdin and prints a reply, e.g. command:ollama run llama3.1
  human                           you type the answer
  desk                            the AI agent you are using answers through files (no API key)
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

from .journal import redact

DEFAULT_CLAUDE_MODEL = "claude-opus-5-5"


class ModelError(Exception):
    """The model could not produce a reply."""


class Model:
    name = "model"
    concurrent = False  # True when several requests may run at the same time
    authority = False  # True when one answer is enough: you, or the AI agent at the desk

    def complete(self, system: str, prompt: str) -> str:
        raise NotImplementedError


class OpenAICompatible(Model):
    concurrent = True

    def __init__(self, model: str, base_url: Optional[str] = None, api_key: Optional[str] = None, timeout: float = 90.0, retries: int = 2) -> None:
        self.model = model
        self.base_url = (base_url or os.environ.get("GAME_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self.api_key = api_key if api_key is not None else (os.environ.get("GAME_API_KEY") or os.environ.get("OPENAI_API_KEY") or "")
        self.timeout, self.retries = timeout, retries
        self.name = f"openai:{model}"
        if not self.base_url.lower().startswith(("http://", "https://")):  # never echo it: it may be a key in the wrong place
            raise ModelError("the API address (GAME_BASE_URL) does not start with http:// or https://, so nothing was sent")

    def complete(self, system: str, prompt: str) -> str:
        body = json.dumps({"model": self.model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}).encode()
        headers = {"Content-Type": "application/json", "User-Agent": "tds-game-agent/0.2"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        last = ""
        for attempt in range(self.retries + 1):
            try:
                request = urllib.request.Request(f"{self.base_url}/chat/completions", data=body, headers=headers, method="POST")
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    data = json.loads(response.read().decode("utf-8", "replace"))
                content = data["choices"][0]["message"]["content"]
                if isinstance(content, list):
                    content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
                if not content:
                    raise ModelError("empty reply")
                return str(content)
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}{self._server_message(e)}"
                if e.code not in (408, 409, 429) and e.code < 500:
                    raise self._error(last) from None
            except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError, TypeError) as e:
                last = f"{type(e).__name__}: {e}"
            if attempt < self.retries:
                time.sleep(1.5 * (attempt + 1))
        raise self._error(last)

    def _error(self, why: str) -> ModelError:
        text = f"{self.name}: {why}"
        if self.api_key:
            text = text.replace(self.api_key, "<key>")
        return ModelError(redact(text))

    def _server_message(self, error: urllib.error.HTTPError) -> str:
        """Why the service refused (unknown model, expired token, no budget left), in its own words."""
        try:
            data = json.loads(error.read(4000).decode("utf-8", "replace"))
            detail = data.get("message") or data.get("error") or ""
            if isinstance(detail, dict):
                detail = detail.get("message") or ""
            text = " ".join(str(detail).split())
        except (OSError, ValueError, AttributeError):
            return ""
        if self.api_key:  # replaced before cutting, so no part of the key can survive
            text = text.replace(self.api_key, "<key>")
        return f" ({redact(text)[:200]})" if text else ""


class Claude(Model):
    concurrent = True

    def __init__(self, model: str = DEFAULT_CLAUDE_MODEL, effort: Optional[str] = None) -> None:
        try:
            import anthropic
        except ImportError:
            raise ModelError("the Claude provider needs the official package: pip install anthropic") from None
        self._anthropic = anthropic
        self.model = model or DEFAULT_CLAUDE_MODEL
        self.effort = effort or os.environ.get("GAME_EFFORT") or "medium"
        self.client = anthropic.Anthropic(timeout=120.0)
        self.name = f"claude:{self.model}"

    def complete(self, system: str, prompt: str) -> str:
        request = dict(model=self.model, max_tokens=16000, system=system, messages=[{"role": "user", "content": prompt}])
        if not self.model.startswith("claude-haiku-4"):
            request["output_config"] = {"effort": self.effort}
        # if a safety classifier declines, let the API retry on its recommended fallback model
        if self.model.startswith(("claude-opus-5", "claude-sonnet-5-5", "claude-fable-5")):
            request.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        try:
            with self.client.beta.messages.stream(**request) as stream:
                message = stream.get_final_message()
        except TypeError as e:
            raise ModelError(f"your anthropic package is too old, run: pip install -U anthropic ({e})") from None
        except self._anthropic.APIStatusError as e:
            raise ModelError(f"{self.name}: HTTP {e.status_code}") from None
        except self._anthropic.APIConnectionError:
            raise ModelError(f"{self.name}: connection failed") from None
        except self._anthropic.AnthropicError as e:
            raise ModelError(f"{self.name}: {e}") from None
        if message.stop_reason == "refusal":
            raise ModelError(f"{self.name}: declined this task")
        text = "".join(block.text for block in message.content if block.type == "text")
        if not text:
            raise ModelError(f"{self.name}: empty reply")
        return text


class Command(Model):
    concurrent = True

    def __init__(self, command: str, timeout: float = 120.0) -> None:
        self.argv = shlex.split(command, posix=os.name != "nt")
        self.argv = [a[1:-1] if len(a) > 1 and a[0] == a[-1] and a[0] in "\"'" else a for a in self.argv]
        if not self.argv:
            raise ModelError("command: needs a program to run")
        self.timeout = timeout
        self.name = f"command:{self.argv[0]}"

    def complete(self, system: str, prompt: str) -> str:
        try:
            done = subprocess.run(self.argv, input=f"{system}\n\n{prompt}\n", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=self.timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ModelError(f"{self.name}: {type(e).__name__}") from None
        if done.returncode != 0 or not done.stdout.strip():
            raise ModelError(f"{self.name}: exit {done.returncode} {done.stderr[:200]}")
        return done.stdout


class Human(Model):
    name = "human"
    authority = True

    def __init__(self, ask: Optional[Callable[[str], str]] = None) -> None:
        self.ask = ask or input

    def complete(self, system: str, prompt: str) -> str:
        print("\n---------- task ----------\n" + prompt + "\n--------------------------")
        reply = self.ask("Your answer (empty to skip): ").strip()
        if not reply:
            raise ModelError("skipped")
        return f"ANSWER: {reply}"


def make_model(spec: str) -> Model:
    provider, _, name = str(spec).strip().partition(":")
    provider = provider.lower()
    if provider in ("claude", "anthropic"):
        return Claude(name or DEFAULT_CLAUDE_MODEL)
    if provider == "openai":
        if not name:
            raise ModelError("openai: needs a model name, for example openai:gpt-4.1-mini")
        return OpenAICompatible(name)
    if provider == "command":
        return Command(name)
    if provider == "human":
        return Human()
    if provider == "desk":
        from .desk import DeskModel

        return DeskModel()
    raise ModelError(f"unknown provider '{provider}' (use claude:, openai:, command:, desk or human)")
