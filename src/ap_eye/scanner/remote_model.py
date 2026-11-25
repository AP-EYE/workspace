"""OpenRouter transport owned by the host; no external network/key in the Worker."""
import asyncio
import json
import math
import subprocess
import threading
import time

import httpx
from scopeweaver_lab.policy import UID


def accounting(settings, receipts, *, error=None):
    def total(name):
        values = [r.get(name) for r in receipts]
        if not values or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in values):
            return None
        return sum(values)
    values = {'input_tokens': total('input_tokens'), 'output_tokens': total('output_tokens'), 'cost_usd': total('cost_usd')}
    return {**settings, **values, 'api_calls': len(receipts), 'last_model_error': error,
            'accounting_complete': all(v is not None for v in values.values()),
            'upstream_request_state': 'responses_received' if receipts and all(r.get('response_received') for r in receipts) else 'unknown'}


class RemoteModel:
    def __init__(self, docker, directory, settings, max_calls):
        self.docker, self.directory, self.settings, self.max_calls = docker, directory, settings, max_calls
        self.pipe = self.thread = None
        self.stopped = threading.Event()
        self.lock = threading.RLock()
        self.receipts = []
        self.error = None
        self.transport_exception_class = None

    def closed(self):
        return self.stopped.is_set() or self.docker.cancelled.is_set() or time.time() >= self.docker.deadline

    def persist(self):
        with self.lock:
            path = self.directory / 'model-usage.tmp'
            path.write_text(json.dumps(self.summary()), encoding='utf-8')
            path.replace(self.directory / 'model-usage.json')

    def summary(self):
        with self.lock:
            return {**accounting(self.settings.public(), self.receipts, error=self.error),
                    'transport_exception_class': self.transport_exception_class}

    async def request(self, payload):
        async with httpx.AsyncClient(timeout=90, follow_redirects=False, trust_env=False) as client:
            async def send():
                async with client.stream('POST', 'https://openrouter.ai/api/v1/chat/completions', json=payload,
                    headers={'Authorization': 'Bearer ' + self.settings.api_key, 'X-Title': 'AP-EYE'}) as response:
                    raw = bytearray()
                    async for part in response.aiter_bytes():
                        raw.extend(part)
                        if len(raw) > 7_000_000:
                            raise ValueError('Oversized model response')
                    return response.status_code, json.loads(raw)
            task = asyncio.create_task(send())
            try:
                async with asyncio.timeout(min(100, max(.1, self.docker.deadline - time.time()))):
                    while not task.done():
                        if self.closed():
                            raise RuntimeError('Model admission closed')
                        await asyncio.wait({task}, timeout=.1)
                    return task.result()
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    def forward(self, value):
        def reject(code, message):
            return {'status': code, 'body': {'error': {'message': message}}}
        with self.lock:
            if self.closed() or self.error:
                return reject(409, 'model_run_closed')
            if len(self.receipts) >= self.max_calls:
                self.error = 'model_call_budget_exceeded'
                return reject(429, self.error)
            if not isinstance(value, dict) or not isinstance(value.get('messages'), list):
                self.error = 'invalid_model_request'
                return reject(400, self.error)
            payload = {k:value[k] for k in ('messages','tools','tool_choice','response_format','parallel_tool_calls') if k in value}
            payload.update(model=self.settings.model, stream=False, temperature=0,
                           max_tokens=self.settings.max_output_tokens, provider={'require_parameters': True})
            # Persist only accounting, never prompts, tool arguments, output, or keys.
            receipt = {'response_received': False}
            self.receipts.append(receipt)
            self.persist()
        try:
            status, body = asyncio.run(self.request(payload))
            with self.lock:
                receipt['response_received'] = True
                if status != 200 or not isinstance(body, dict) or not isinstance(body.get('choices'), list):
                    self.error = 'model_upstream_' + str(status)
                    return reject(502, self.error)
                usage = body.get('usage') or {}
                receipt.update(input_tokens=usage.get('prompt_tokens'), output_tokens=usage.get('completion_tokens'),
                               cost_usd=usage.get('cost'))
            return {'status': 200, 'body': body}
        except Exception as error:
            with self.lock:
                self.error = 'model_request_interrupted' if self.closed() else 'model_transport_failed'
                self.transport_exception_class = type(error).__name__
            return reject(502, self.error)
        finally:
            self.persist()

    def start(self, container):
        self.pipe = subprocess.Popen(self.docker.command + ['exec','-i','--user',UID,container,
            'python','-u','-m','ap_eye.scanner.model_pipe'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        ready = threading.Event()
        def pump():
            try:
                if json.loads(self.pipe.stdout.readline(4096)) != {'ready':True}:
                    return
                ready.set()
                while not self.closed():
                    line = self.pipe.stdout.readline(4_000_001)
                    if not line or len(line)>4_000_000:
                        break
                    answer = self.forward(json.loads(line))
                    if self.closed():
                        break
                    self.pipe.stdin.write((json.dumps(answer)+'\n').encode())
                    self.pipe.stdin.flush()
            except (ValueError, OSError):
                self.error = self.error or 'model_pipe_closed'
        self.thread = threading.Thread(target=pump, daemon=True, name='artex-model-pipe')
        self.thread.start()
        if not ready.wait(10):
            raise RuntimeError('Model pipe did not start')

    def close(self):
        self.stopped.set()
        if self.pipe:
            if self.pipe.poll() is None:
                self.pipe.terminate()
            try:
                self.pipe.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.pipe.kill()
                self.pipe.wait(timeout=5)
        if self.thread:
            self.thread.join(timeout=5)
        if self.pipe and (not self.thread or not self.thread.is_alive()):
            self.pipe.stdin.close()
            self.pipe.stdout.close()
        self.persist()
        return not self.thread or not self.thread.is_alive()
