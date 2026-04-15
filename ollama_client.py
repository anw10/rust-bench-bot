"""
ollama_client.py — Thin wrapper around Ollama's local HTTP API.

Ollama exposes a simple REST API at localhost:11434.
Docs: https://github.com/ollama/ollama/blob/main/docs/api.md

"""

import json
import time
from typing import Iterator
import urllib.request
import urllib.error


class OllamaClient:

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "qwen3.5:9b",
        timeout: int = 300,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def generate(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.2,  # Low temp = more deterministic, better for code
        top_p: float = 0.9,
        max_tokens: int = 4096,
        stream: bool = True,
    ) -> str:
        """
        Send a prompt and return the full response text.
        Uses streaming by default so you see progress on long generations.
        """

        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": stream,
            "options": {
                "num_predict": max_tokens,
                "stop": ["```\n\n```", "Human:", "User:"],
            },
        }
        if system:
            payload["system"] = system

        url = f"{self.base_url}/api/generate"
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        full_response = []
        tokens_generated = 0
        start = time.time()

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                print("  Generating", end="", flush=True)
                for line in resp:
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line.decode("utf-8"))
                    except json.JSONDecodeError:
                        continue

                    token = chunk.get("response", "")
                    full_response.append(token)
                    tokens_generated += 1

                    # Progress indicator every 50 tokens
                    if tokens_generated % 50 == 0:
                        print(".", end="", flush=True)

                    if chunk.get("done", False):
                        elapsed = time.time() - start
                        tps = tokens_generated / elapsed if elapsed > 0 else 0
                        print(f" [{tokens_generated} tokens, {tps:.0f} tok/s]")
                        break

        except urllib.error.URLError as e:
            raise ConnectionError(
                f"Could not reach Ollama at {self.base_url}. "
                f"Is Ollama running? Try: ollama serve\n{e}"
            )

        return "".join(full_response)
