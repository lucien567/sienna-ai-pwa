"""Offline checks for the settings test button's selected route."""
import asyncio
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

from server.attachments import AttachmentStore
from server.codex_app_server import CodexAppServerError, CodexAppServerEvent
from server.events import EventHub
from server.storage import ChatStorage
from server.visual_works import ImageTestError, Profile, VisualService


class SelectedImageTestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.storage = ChatStorage(self.root/'home.db')
        self.service = VisualService(self.storage, AttachmentStore(self.root/'uploads'), EventHub())
        self.home = self.root/'codex'
        self.path = self.home/'generated_images'/'thread-test'/'native.png'
        self.path.parent.mkdir(parents=True)
        supplied = os.environ.get('SIENNA_TEST_CODEX_IMAGE')
        if supplied:
            self.data = Path(supplied).read_bytes()
        else:
            output = io.BytesIO()
            Image.new('RGB', (8, 6), 'black').save(output, 'PNG')
            self.data = output.getvalue()
        self.path.write_bytes(self.data)
        self.image = {'id':'image-test', 'thread_id':'thread-test', 'turn_id':'turn-test',
                      'status':'completed', 'savedPath':str(self.path)}
        self.patcher = patch('server.native_image_test._CHAT_HOME', self.home)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    async def wait_tasks(self):
        if self.service.tasks:
            await asyncio.gather(*list(self.service.tasks.values()))

    async def test_native_uses_isolated_selected_codex_model_and_test_storage(self):
        calls = []
        reference = self.service.attachments.upload('reference.png', 'image/png', self.data)
        references = self.service.attachments.resolve([reference])
        async def stream(command, **options):
            calls.append((command, options))
            yield CodexAppServerEvent('request_dispatching')
            yield CodexAppServerEvent('request_submitted')
            yield CodexAppServerEvent('image_generated', image=self.image)
            raise AssertionError('stop after the first image')
        with patch('server.native_image_test.stream_codex_app_server', stream), patch('server.visual_works.generate', side_effect=AssertionError('no external generation')):
            first = await self.service.test_native('black shirt', 'selected-model', 'a'*32, references)
            duplicate = await self.service.test_native('black shirt', 'selected-model', 'a'*32, references)
            self.assertEqual(first['id'], duplicate['id'])
            await self.wait_tasks()
            again = await self.service.test_native('black shirt', 'selected-model', 'a'*32, references)
            self.assertEqual(again['id'], first['id'])
        self.assertEqual(len(calls), 1)
        command, options = calls[0]
        self.assertIn('features.image_generation=true', command)
        self.assertNotIn('Lucien Core', repr(command))
        self.assertEqual(options['model'], 'selected-model')
        self.assertEqual(options['image_paths'], [references[0]['path']])
        self.assertNotIn('chat', options)
        self.assertNotIn('dynamic_tools', options)
        result = self.service.latest_test()
        self.assertEqual((result['status'], result['test_mode'], result['model']), ('succeeded','native','selected-model'))
        attachment, = result['result']['attachments']
        self.assertEqual(Path(self.service.attachments.resolve([attachment])[0]['path']).read_bytes(), self.data)
        self.assertEqual(self.path.read_bytes(), self.data)
        with self.storage._database() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM messages').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM visual_jobs').fetchone()[0], 1)

    async def test_uncertain_native_request_is_not_repeated_or_replaced(self):
        calls = []
        async def stream(*args, **kwargs):
            calls.append(1)
            yield CodexAppServerEvent('request_dispatching')
            yield CodexAppServerEvent('request_submitted')
            raise CodexAppServerError('disconnected')
        with patch('server.native_image_test.stream_codex_app_server', stream), patch('server.visual_works.generate', side_effect=AssertionError('no fallback')):
            job = await self.service.test_native('test', 'model', 'b'*32)
            await self.wait_tasks()
            self.assertEqual(self.service.test_status(job['id'])['status'], 'unknown')
            await self.service.recover()
            await self.service.test_native('test', 'model', 'b'*32)
        self.assertEqual(len(calls), 1)

    async def test_no_native_image_is_reported_without_external_fallback(self):
        async def stream(*args, **kwargs):
            yield CodexAppServerEvent('completed', text='当前模型没有原生生图工具')
        with patch('server.native_image_test.stream_codex_app_server', stream), patch('server.visual_works.generate', side_effect=AssertionError('no fallback')):
            job = await self.service.test_native('test', 'model', 'c'*32)
            await self.wait_tasks()
        result = self.service.test_status(job['id'])
        self.assertEqual(result['status'], 'failed')
        self.assertIn('没有原生生图工具', result['error'])

    async def test_import_failure_resumes_only_local_artifact(self):
        image = {**self.image, 'savedPath':str(self.path.with_name('later.png'))}
        calls = []
        async def stream(*args, **kwargs):
            calls.append(1)
            yield CodexAppServerEvent('image_generated', image=image)
        with patch('server.native_image_test.stream_codex_app_server', stream):
            job = await self.service.test_native('test', 'model', 'd'*32)
            await self.wait_tasks()
            self.assertEqual(self.service.test_status(job['id'])['status'], 'download_failed')
            Path(image['savedPath']).write_bytes(self.data)
            self.service.test_status(job['id'], resume=True)
            await self.wait_tasks()
            self.assertEqual(self.service.test_status(job['id'])['status'], 'succeeded')
        self.assertEqual(len(calls), 1)

    async def test_restart_and_busy_other_route_do_not_generate(self):
        with patch.object(self.service, 'schedule'):
            job = await self.service.test_native('test', 'model', 'e'*32)
        profile = Profile(label='external', base_url='https://mock.test/v1', model='external')
        with self.assertRaises(ImageTestError):
            await self.service.test_generate(profile, 'test', 'f'*32)
        self.service.update(job['id'], status='processing', submission_state='accepted')
        await self.service.recover()
        self.assertEqual(self.service.test_status(job['id'])['status'], 'unknown')
        self.assertFalse(self.service.tasks)

    async def test_settings_endpoint_dispatches_draft_choice_and_rejects_stale_pages(self):
        from server import main
        from server.test_auth import asgi_request
        headers = {'Authorization':'Bearer image-test-secret', 'Content-Type':'application/json'}
        body = {'channel':'codex', 'mode':'native', 'prompt':'test', 'request_id':'f'*32}
        with (patch.object(main.relay_auth, '_secret', 'image-test-secret'),
              patch.object(main, 'storage', self.storage),
              patch.object(main, 'attachment_store', self.service.attachments),
              patch.object(main, 'visual_service', self.service),
              patch.object(main.local_executor, 'chat_settings', return_value={'resolved_model':'selected-model'}),
              patch.object(self.service, 'test_native', new=AsyncMock(return_value={'status':'queued'})) as native,
              patch.object(self.service, 'test_generate', new=AsyncMock(return_value={'status':'queued'})) as external):
            async def post(values):
                return await asgi_request(main.app, 'POST', '/relay/app/imagen/config/test', headers, json.dumps(values).encode())
            result = await post(body)
            self.assertEqual(result.status_code, 200)
            native.assert_awaited_once_with('test', 'selected-model', 'f'*32, [])
            external.assert_not_awaited()
            result = await post({**body, 'channel':'openai_compatible'})
            self.assertEqual(result.status_code, 400)
            self.assertIn('不会改用外接服务', result.json()['error'])
            external.assert_not_awaited()
            result = await post({**body, 'mode':'external', 'profile':{'label':'external','base_url':'https://mock.test/v1','model':'external'}})
            self.assertEqual(result.status_code, 200)
            external.assert_awaited_once()
            result = await post({'prompt':'test','request_id':'a'*32})
            self.assertEqual(result.status_code, 409)
