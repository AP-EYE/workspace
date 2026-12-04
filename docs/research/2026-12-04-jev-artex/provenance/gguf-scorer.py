"""Local SemIf-compatible option scoring with explicit CPU or CUDA offload.

Uses the pinned SemIf prompt/tokenizer contract without editing vendor sources.
GPU requests fail when offload is unsupported; there is no silent CPU fallback.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
from time import perf_counter


class GGUFScorer:
    def __init__(self, gguf, tokenizer_path, revision, *, device="cpu", threads=6, context_tokens=2048):
        if device not in {"cpu", "cuda"}:
            raise ValueError("device must be cpu or cuda")
        if type(threads) is not int or threads < 1:
            raise ValueError("threads must be a positive integer")
        if type(context_tokens) is not int or not 256 <= context_tokens <= 8192:
            raise ValueError("invalid context token bound")
        gguf, tokenizer_path = Path(gguf), Path(tokenizer_path)
        if not gguf.is_file() or not tokenizer_path.is_dir():
            raise ValueError("existing local GGUF and tokenizer directory required")
        import llama_cpp
        import transformers
        if device == "cuda" and not llama_cpp.llama_supports_gpu_offload():
            raise RuntimeError("requested CUDA offload is unsupported by this llama.cpp build")
        from transformers import AutoTokenizer
        self.tokenizer = AutoTokenizer.from_pretrained(str(tokenizer_path), local_files_only=True, trust_remote_code=False)
        digest = hashlib.sha256()
        with gguf.open("rb") as stream:
            for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                digest.update(block)
        self.metadata = {"backend": "llamacpp-high-level-last-logits", "device_requested": device,
                         "n_gpu_layers_requested": -1 if device == "cuda" else 0,
                         "gpu_offload_supported": bool(llama_cpp.llama_supports_gpu_offload()),
                         "threads": threads, "context_tokens": context_tokens,
                         "gguf": {"file": gguf.name, "bytes": gguf.stat().st_size, "sha256": digest.hexdigest()},
                         "tokenizer_revision": revision, "llama_cpp_python_version": llama_cpp.__version__,
                         "transformers_version": transformers.__version__}
        self.context_tokens = context_tokens
        self.model = llama_cpp.Llama(model_path=str(gguf), n_gpu_layers=-1 if device == "cuda" else 0,
                                     n_ctx=context_tokens, n_batch=512, n_threads=threads,
                                     logits_all=False, verbose=True)

    def __call__(self, row: dict) -> dict:
        import numpy as np
        from semif_phase1.direct import encode_prompt, PROMPT_VERSION
        from semif_phase1.core import direct_messages, softmax
        started = perf_counter()
        tokens, slots, digest = encode_prompt(self.tokenizer, row, self.context_tokens - 64)
        rendered = self.tokenizer.apply_chat_template(direct_messages(row), tokenize=False,
                       add_generation_prompt=True, enable_thinking=False)
        if self.model.tokenize(rendered.encode(), add_bos=False, special=True) != tokens:
            raise ValueError("GGUF and reference tokenizer disagree")
        self.model.reset()
        forward_started = perf_counter()
        self.model.eval(tokens)
        # Current llama-cpp-python does not populate model.scores when logits_all
        # is false. Read the last-output C logits directly, not an uninitialized array.
        pointer = self.model._ctx.get_logits()
        if not pointer:
            raise RuntimeError("no last-position logits returned")
        vocabulary = np.ctypeslib.as_array(pointer, shape=(self.model.n_vocab(),))
        logits = [float(vocabulary[index]) for index in slots]
        if not all(math.isfinite(value) for value in logits):
            raise ValueError("nonfinite option logits")
        return {"id": row["id"], "option_ids": [option["id"] for option in row["options"]],
                "probabilities": softmax(logits), "option_logits": logits,
                "answer_token_ids": slots, "input_tokens": len(tokens), "prompt_sha256": digest,
                "prompt_version": PROMPT_VERSION, "model": self.metadata,
                "forward_seconds": perf_counter() - forward_started,
                "total_seconds": perf_counter() - started,
                "probability_status": "uncalibrated conditional option scores, not authorization confidence"}

    def close(self):
        model, self.model = self.model, None
        if model is not None:
            model.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
