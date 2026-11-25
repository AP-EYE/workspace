"""Provider configuration, bounded transport and secret-free accounting."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from ap_eye.scanner.model_settings import ModelSettings
from ap_eye.scanner.remote_model import RemoteModel, accounting


class RemoteModelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.settings = ModelSettings('openrouter', 'vendor/model:free', 16384, 512, 'private-api-key')
        self.docker = SimpleNamespace(cancelled=threading.Event(), deadline=time.time()+60)
        self.model = RemoteModel(self.docker, Path(self.temp.name), self.settings, 2)

    def test_default_remains_pinned_local_model_without_credentials(self):
        with patch.dict(os.environ, {}, clear=True):
            settings = ModelSettings.from_environment(require_key=True)
        self.assertEqual(settings.provider, 'local')
        self.assertFalse(settings.public()['external_api'])

    def test_external_model_requires_explicit_config_and_secret_stays_private(self):
        with patch.dict(os.environ, {'AP_EYE_ARTEX_MODEL_PROVIDER':'openrouter'}, clear=True):
            with self.assertRaises(ValueError): ModelSettings.from_environment(require_key=True)
            os.environ['AP_EYE_ARTEX_MODEL']='vendor/model:free'
            with self.assertRaises(ValueError): ModelSettings.from_environment(require_key=True)
            os.environ['OPENROUTER_API_KEY']='private-api-key'
            settings=ModelSettings.from_environment(require_key=True)
        self.assertNotIn('private-api-key', repr(settings)+json.dumps(settings.public())+json.dumps(settings.worker_config()))
        with patch.dict(os.environ, {'AP_EYE_ARTEX_MODEL_PROVIDER':'arbitrary-url'}, clear=True):
            with self.assertRaises(ValueError): ModelSettings.from_environment()

    def test_model_and_limits_are_server_owned_and_only_usage_is_saved(self):
        response={'choices':[{'message':{'content':'private-response'}}], 'usage':{'prompt_tokens':9,'completion_tokens':3,'cost':0}}
        request=AsyncMock(return_value=(200,response))
        with patch.object(self.model,'request',request):
            answer=self.model.forward({'messages':[{'role':'user','content':'private-prompt'}],
                'model':'paid/unapproved','max_tokens':999999,'api_key':'do-not-forward','stream':True,'plugins':[{'id':'web'}]})
        self.assertEqual(answer['status'],200)
        sent=request.call_args.args[0]
        self.assertEqual((sent['model'],sent['max_tokens'],sent['stream']),('vendor/model:free',512,False))
        self.assertNotIn('plugins',sent);self.assertNotIn('api_key',sent)
        saved=(Path(self.temp.name)/'model-usage.json').read_text()
        for value in ('private-api-key','private-response','private-prompt','do-not-forward'):
            self.assertNotIn(value,saved)
        self.assertEqual(self.model.summary()['cost_usd'],0)

    def test_quota_error_is_not_retried_or_reported_as_user_cancel(self):
        request=AsyncMock(return_value=(429,{'error':{'message':'private-api-key'}}))
        with patch.object(self.model,'request',request):
            first=self.model.forward({'messages':[]})
            second=self.model.forward({'messages':[]})
        self.assertEqual(request.call_count,1)
        self.assertEqual((first['status'],second['status']),(502,409))
        self.assertFalse(self.docker.cancelled.is_set())
        self.assertNotIn('private-api-key',json.dumps(first)+json.dumps(self.model.summary()))
        self.assertIsNone(self.model.summary()['cost_usd'])

    def test_expired_cancelled_and_call_limit_do_not_send_more_requests(self):
        request=AsyncMock(return_value=(200,{'choices':[],'usage':{}}))
        with patch.object(self.model,'request',request):
            self.docker.cancelled.set()
            self.assertEqual(self.model.forward({'messages':[]})['status'],409)
            self.docker.cancelled.clear();self.docker.deadline=time.time()-1
            self.assertEqual(self.model.forward({'messages':[]})['status'],409)
            self.docker.deadline=time.time()+60
            self.model.forward({'messages':[]});self.model.forward({'messages':[]})
            self.assertEqual(self.model.forward({'messages':[]})['status'],429)
        self.assertEqual(request.call_count,2)

    def test_unknown_or_partial_accounting_is_not_zero(self):
        for rows in ([],[{'response_received':False}], [{'response_received':True,'input_tokens':9,'output_tokens':2}]):
            value=accounting(self.settings.public(),rows)
            self.assertFalse(value['accounting_complete']);self.assertIsNone(value['cost_usd'])
        self.assertEqual(accounting({},[{'response_received':False}])['upstream_request_state'],'unknown')

    def test_cancel_interrupts_inflight_transport(self):
        released=threading.Event()
        class Client:
            def __init__(self,**kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self,*args): pass
            def stream(self,*args,**kwargs): return self
            async def aiter_bytes(self):
                try:
                    self_outer.docker.cancelled.set()
                    await asyncio.sleep(30)
                    yield b'{}'
                finally: released.set()
        self_outer=self
        started=time.monotonic()
        with patch('ap_eye.scanner.remote_model.httpx.AsyncClient',Client):
            self.model.forward({'messages':[]})
        self.assertLess(time.monotonic()-started,2)
        self.assertTrue(released.is_set())
        self.assertEqual(self.model.summary()['upstream_request_state'],'unknown')
        self.assertEqual(self.model.summary()['transport_exception_class'], 'RuntimeError')


if __name__ == '__main__':
    unittest.main()
