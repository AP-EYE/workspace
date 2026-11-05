"""Model backends. One concrete backend for now (Ollama, local); others plug in here later."""

from .ollama import OllamaBackend

__all__ = ["OllamaBackend"]
