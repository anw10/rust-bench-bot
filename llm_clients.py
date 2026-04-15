"""
LLM client interfaces and adapters.
Supports multiple backends (Ollama, OpenAI) behind a common interface.
"""

from abc import ABC, abstractmethod
from openai import OpenAI
import os
from dotenv import load_dotenv

load_dotenv()


class LLMClient(ABC):
    @abstractmethod
    def generate(self, prompt: str) -> str:
        pass


class OllamaClientWrapper(LLMClient):
    def __init__(self, *args, **kwargs):
        from .ollama_client import OllamaClient

        self._inner = OllamaClient(*args, **kwargs)

    def generate(self, prompt: str) -> str:
        return self._inner.generate(prompt)


class OpenAIClient(OpenAI):

    def generate(self, prompt: str) -> str:
        client = OpenAI(
            api_key=os.getenv("OPENAI_API_KEY"),
        )
        response = client.responses.create(
            model="gpt-5.4-mini",
            reasoning={"effort": "low"},
            instructions="You are a helpful assistant that writes the best Rust benchmark code based on the provided API functions and makes them successfully compile.",
            input=prompt,
        )
        return response.output_text

    def generate_tests(self, prompt: str) -> str:
        client = OpenAI(
            api_key=os.getenv("OPENAI_API_KEY"),
        )
        response = client.responses.create(
            model="gpt-5.4-mini",
            reasoning={"effort": "low"},
            instructions="You are a helpful assistant that writes the best Rust integration test code based on the provided API functions and makes these integration tests successfully compile.",
            input=prompt,
        )
        return response.output_text
