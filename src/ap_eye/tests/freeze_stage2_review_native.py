"""Freeze native, one-case-at-a-time review after an incomplete Ollama attempt."""
import argparse
from pathlib import Path

from ap_eye.tests import blind_review_stage2_memos as audit
from ap_eye.tests.freeze_stage2_review_followup import SYSTEM


def freeze(previous, output):
    old, _ = audit.verify_seal(previous)
    if output.exists():
        raise ValueError('new output directory required')
    packet = audit.read(previous / 'packet.json')
    packet['protocol'] = 'ap-eye.blind-label-review/3'
    audit.write_new(output / 'packet.json', packet)
    audit.write_new(output / 'mapping.json', audit.read(previous / 'mapping.json'))
    prompt = SYSTEM + '''
There is exactly ONE case in this call. Return exactly this JSON structure:
{"reviews":[{"review_id":"the supplied ID","objects":[{"id":1,"access":"returned or blocked or unknown","intent":"allowed or denied or unknown"}],"reason":"One concise evidence-based explanation, at most 45 words","source_refs":["source IDs"],"limitations":[],"verdict":"normal or hold or BOLA"}]}
The example's id=1 is only a type illustration; use the actual target IDs.
Do NOT output a label field. Write objects, reason, sources and limitations first,
then verdict as the LAST field. Do not repeat objects or reproduce source code.
Decide whether reading is intended from the product wording, NEVER from the fact
that the server returned it. A returned private memo does not grant permission.
Do not put markdown fences, commentary, or text outside the JSON object.
'''
    (output / 'system.txt').write_text(prompt, encoding='utf-8', newline='\n')
    value = {**old, 'protocol': 'ap-eye.blind-label-review/3', 'frozen_at': audit.now(),
        'files': {name: audit.digest(output / name) for name in ('packet.json', 'mapping.json', 'system.txt')},
        'backend': 'llamacpp', 'batch_size': 1, 'verdict_last': True,
        'reviewer_model': 'apeye176-reviewer-qwen3-4b',
        'runtime_image': 'ghcr.io/ggml-org/llama.cpp@sha256:3944f77ce0553ebd2d5466871fa73d1de998b981be5442424e18157013fe62fd',
        'runtime_version': 'b12030',
        'runtime_arguments': ['-m', '/models/model.gguf', '--alias', 'apeye176-reviewer-qwen3-4b', '--ctx-size', '8192', '--threads', '6', '--parallel', '1', '--host', '0.0.0.0', '--port', '8080', '--no-webui', '--jinja', '--reasoning-format', 'none'],
        'runtime_weights_sha256_verified_before_run': True,
        'options': {'temperature': 0.7, 'top_p': 0.8, 'top_k': 20, 'min_p': 0,
                    'seed': 176182, 'max_tokens': 1024},
        'sampling_source': 'https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507#best-practices',
        'previous_seal_sha256': audit.digest(previous / 'seal.json'),
        'method_change_reason': 'Previous incomplete response emitted label before facts despite schema property order, then repeated invalid text to the token limit. Use a native loopback backend, one case per request, JSON-only generation without answer schema constraints, and verify actual final-verdict field order. All three labels remain permitted. Model and sources are unchanged from round 2; no old labels or previous outputs are supplied.'}
    value.pop('think', None)
    value.pop('reviewer_model_digest', None)  # native model identity is its verified GGUF hash
    audit.write_new(output / 'freeze.json', value)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    freeze(args.previous, args.output)
