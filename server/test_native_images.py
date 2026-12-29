"""Offline coverage for Codex artifacts and user-selected generation routes."""
import asyncio
import base64
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

from server.attachments import AttachmentStore
from server.capabilities import CapabilityError, EXECUTE, READ_SKILL, call_chat_tool, compact_directory, read_skill
from server.codex_app_server import stream_codex_app_server
from server.codex_chat import _codex_events, build_codex_command
from server.collections import image_bytes, manage
from server.events import EventHub
from server.image_routes import ImageRoute, image_routes, resolve_image_route, save_image_route, use_image_route
from server.inner_actions import hook_decision_rules
from server.space_context import SpaceContinuity
from server.storage import ChatStorage
from server.test_codex_app_server import _FakeProcess, _happy_messages
from server.visual_works import Profile, VisualService


class NativeImageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.home = self.root / 'codex'
        self.path = self.home / 'generated_images' / 'thr_1' / 'exec-artwork.png'
        self.path.parent.mkdir(parents=True)
        supplied = os.environ.get('SIENNA_TEST_CODEX_IMAGE')
        if supplied:
            self.data = Path(supplied).read_bytes()
        else:
            output = io.BytesIO()
            Image.new('RGB', (12, 10), 'black').save(output, 'PNG')
            self.data = output.getvalue()
        self.path.write_bytes(self.data)
        self.storage = ChatStorage(self.root / 'home.db')
        self.events = EventHub()
        self.visual = VisualService(self.storage, AttachmentStore(self.root / 'uploads'), self.events)
        self.continuity = SpaceContinuity(self.storage, None)
        self.continuity.visual_service = self.visual
        self.source = self.storage.save_message('main', 'sienna', 'codex', 'user', '画图', [])
        self.reply = self.storage.save_message('main', 'lucien', 'codex', 'assistant', '图片', [],
                                              reply_to_message_id=self.source['id'])
        self.item = dict(type='imageGeneration', id='exec-artwork', status='completed',
                         savedPath=str(self.path), revisedPrompt='black shirt',
                         thread_id='thr_1', turn_id='turn_1')

    async def test_native_event_import_delivery_deduplication_and_collection(self):
        save_image_route(self.storage, 'codex', 'native')
        messages = _happy_messages()
        item = {k: v for k, v in self.item.items() if k not in ('thread_id', 'turn_id')}
        # Even if completion arrives twice, both the artifact and message are unique.
        messages[3:3] = [dict(method='item/completed', params={'item': item})] * 2
        messages.insert(3, dict(method='item/completed', params={'threadId': 'other-thread', 'turnId': 'old-turn', 'item': item}))
        process = _FakeProcess(messages)
        async def spawn(*args, **kwargs):
            return process
        def stream(command, **kwargs):
            return stream_codex_app_server(command, **kwargs, spawn=spawn)
        updates = self.events.stream('main')
        await anext(updates)
        try:
            with patch('server.codex_chat._CHAT_HOME', self.home), patch('server.codex_chat.stream_codex_app_server', stream):
                events = [event async for event in _codex_events('prompt', command=['codex', 'app-server', '--stdio'],
                          space_continuity=self.continuity, current_message_id=self.source['id'])]
            self.assertEqual(sum(event.kind == 'image_generated' for event in events), 2)
            update = await anext(updates)
            self.assertIn('/relay/uploads/', update)
            with self.storage._database() as db:
                rows = db.execute('SELECT * FROM visual_jobs').fetchall()
            self.assertEqual(len(rows), 1)
            job = dict(rows[0])
            self.assertEqual(job['status'], 'succeeded')
            self.assertEqual(job['protocol'], 'codex_native')
            attachment, = json.loads(self.storage.message_by_id(self.reply['id'])['attachments'])
            self.assertEqual(attachment['visual_job'], job['id'])
            saved_path = self.visual.attachments.resolve([attachment])[0]['path']
            self.assertEqual(Path(saved_path).read_bytes(), self.data)
            self.assertEqual(self.path.read_bytes(), self.data)
            self.assertEqual(self.visual.status(self.source, job['id'])['status'], 'succeeded')
            collection = manage(self.storage, 'add', {'job_id': job['id'], 'name': '原图'}, self.source, self.visual)
            self.assertEqual(image_bytes(self.storage, collection['id'])[0], self.data)
            self.assertEqual(collection['source']['message_id'], self.reply['id'])
            # After process/service replacement the same receipt still cannot duplicate the file.
            restarted = VisualService(self.storage, self.visual.attachments, self.events)
            again = await restarted.import_codex_image(self.source, self.item, codex_home=self.home)
            self.assertEqual(again['id'], job['id'])
            self.assertEqual(len(list(self.visual.attachments.root.iterdir())), 1)
        finally:
            await updates.aclose()

    async def test_import_before_reply_exists_uses_existing_final_attachment_step(self):
        source = self.storage.save_message('main', 'sienna', 'codex', 'user', '再画一张', [])
        item = {**self.item, 'id': 'another-artwork'}
        job = await self.visual.import_codex_image(source, item, codex_home=self.home)
        self.assertEqual(job['status'], 'succeeded')
        reply = self.storage.save_message('main', 'lucien', 'codex', 'assistant', '好了', [], reply_to_message_id=source['id'])
        self.visual.attach_ready(source['id'])
        self.visual.attach_ready(source['id'])
        self.assertEqual(len(json.loads(self.storage.message_by_id(reply['id'])['attachments'])), 1)

    async def test_failed_import_resumes_local_file_only(self):
        missing = self.path.with_name('temporarily-missing.png')
        item = {**self.item, 'savedPath': str(missing)}
        with patch('server.visual_works.generate', side_effect=AssertionError('must not generate')):
            job = await self.visual.import_codex_image(self.source, item, codex_home=self.home)
            self.assertEqual(job['status'], 'download_failed')
            self.assertTrue(job['can_resume'])
            missing.write_bytes(self.data)
            # Repeated delivery notifications do not automatically retry an import failure.
            again = await self.visual.import_codex_image(self.source, item, codex_home=self.home)
            self.assertEqual(again['status'], 'download_failed')
            self.visual.status(self.source, job['id'], resume=True)
            await asyncio.gather(*list(self.visual.tasks.values()))
            self.assertEqual(self.visual.status(self.source, job['id'])['status'], 'succeeded')

    async def test_outside_codex_path_is_rejected_and_upstream_failure_is_not_resubmitted(self):
        outside = self.root / 'private.png'
        outside.write_bytes(self.data)
        with patch('server.visual_works.generate', side_effect=AssertionError('must not generate')):
            job = await self.visual.import_codex_image(self.source, {**self.item, 'savedPath': str(outside)}, codex_home=self.home)
            self.assertEqual(job['status'], 'download_failed')
            self.assertEqual(json.loads(self.storage.message_by_id(self.reply['id'])['attachments']), [])
            failed = await self.visual.import_codex_image(self.source, {**self.item, 'id': 'failed', 'status': 'failed',
                        'failure': {'message': 'upstream unavailable'}}, codex_home=self.home)
            self.assertEqual(failed['status'], 'failed')
            self.assertFalse(failed['can_resume'])

    async def test_inline_image_completion_uses_same_storage(self):
        item = {**self.item, 'savedPath': None, 'result': base64.b64encode(self.data).decode()}
        job = await self.visual.import_codex_image(self.source, item, codex_home=self.home)
        self.assertEqual(job['status'], 'succeeded')
        self.assertNotIn(item['result'], self.visual.job(job['id'])['request_data'])

    async def test_channel_preferences_and_native_execution_gate(self):
        self.assertEqual(image_routes(self.storage), {})
        save_image_route(self.storage, 'codex', 'native')
        save_image_route(self.storage, 'openai_compatible', 'external')
        self.assertEqual(resolve_image_route(self.storage, 'anthropic_compatible').mode, '')
        with use_image_route(resolve_image_route(self.storage, 'codex')):
            self.assertIn('原生生图', compact_directory())
            skill = read_skill(self.storage, 'image_generation')
            self.assertEqual([op['id'] for op in skill['operations']], ['image.status'])
            self.assertEqual(skill['configured_instructions'], '')
            self.assertNotIn('image.generate', hook_decision_rules())
            for operation in ('image.generate', 'image.edit'):
                with self.assertRaises(CapabilityError):
                    await call_chat_tool(self.continuity, EXECUTE, {'capability': operation, 'arguments': {'prompt': 'test'}}, self.source['id'])
        with use_image_route(ImageRoute('openai_compatible', 'native')):
            self.assertIn('尚未接入', compact_directory())
        with use_image_route(resolve_image_route(self.storage, 'openai_compatible')):
            self.assertEqual([op['id'] for op in read_skill(self.storage, 'image_generation')['operations']],
                             ['image.generate', 'image.edit', 'image.status'])
        save_image_route(self.storage, 'codex', '')
        self.assertEqual(image_routes(self.storage), {'openai_compatible': 'external'})

    async def test_codex_command_selection_and_actual_tool_skill_match(self):
        seen = []
        async def stream(command, **kwargs):
            seen.append(command)
            skill = json.loads(await kwargs['call_dynamic_tool'](READ_SKILL, {'skill': 'image_generation'}))['result']
            seen.append(skill)
            if False:
                yield None
        for mode, override in [('native', 'true'), ('external', 'false'), ('', None)]:
            save_image_route(self.storage, 'codex', mode)
            with patch('server.codex_chat.stream_codex_app_server', stream):
                _ = [event async for event in _codex_events('prompt', space_continuity=self.continuity,
                                                            current_message_id=self.source['id'])]
            command, skill = seen[-2:]
            if override is None:
                self.assertFalse(any('features.image_generation=' in word for word in command))
            else:
                self.assertIn('features.image_generation=' + override, command)
            self.assertEqual(any(op['id'] == 'image.generate' for op in skill['operations']), mode != 'native')
        self.assertIn('features.image_generation=false', build_codex_command(native_image=False))

    async def test_api_native_selection_changes_skill_and_blocks_external_execution(self):
        from server.integrations import LocalExecutor
        for provider in ('openai_compatible', 'anthropic_compatible'):
            with self.subTest(provider=provider):
                save_image_route(self.storage, provider, 'native')
                requests = []
                anthropic = provider == 'anthropic_compatible'
                async def request(_url, *, body, **kwargs):
                    requests.append(copy.deepcopy(body))
                    index = len(requests)
                    if index <= 2:
                        name, arguments = ((READ_SKILL, {'skill': 'image_generation'}) if index == 1 else
                                           (EXECUTE, {'capability': 'image.generate', 'arguments': {'prompt': 'test'}}))
                        if anthropic:
                            return {'content': [{'type': 'tool_use', 'id': str(index), 'name': name, 'input': arguments}]}
                        return {'choices': [{'message': {'tool_calls': [{'id': str(index), 'type': 'function',
                                'function': {'name': name, 'arguments': json.dumps(arguments)}}]}}]}
                    return ({'content': [{'type': 'text', 'text': '不可用'}]} if anthropic else
                            {'choices': [{'message': {'content': '不可用'}}]})
                executor = LocalExecutor(self.storage, self.root / (provider + '.json'), {provider: {
                    'base_url': 'https://mock.test/v1', 'api_key': 'mock', 'model': 'mock', 'stream_enabled': False,
                }}, request=request, space_continuity=self.continuity)
                with patch.object(self.visual, 'submit', new=AsyncMock(side_effect=AssertionError('no fallback'))):
                    result = await executor.execute({'provider_id': provider, 'text': 'test',
                                                      'current_message_id': self.source['id'], '_allow_local_memory': True})
                self.assertEqual(result['text'], '不可用')
                prefix = requests[0]['system'] if anthropic else requests[0]['messages'][0]['content']
                self.assertIn('尚未接入原生生图', prefix)
                self.assertIn('外接生图入口已关闭', json.dumps(requests[-1], ensure_ascii=False))
                self.assertIn('image.status', json.dumps(requests[1], ensure_ascii=False))

    def test_settings_api_preserves_separate_channels_and_existing_external_profiles(self):
        from server import main
        from pydantic import ValidationError
        profiles = self.visual.configure(profile=Profile(label='external', base_url='https://mock.test/v1', model='mock', key='mock'))
        with patch('server.main.storage', self.storage):
            self.assertEqual(main.get_image_routes()['routes'], {})
            main.update_image_route(main.ImageRouteUpdate(channel='codex', mode='native'))
            saved = main.update_image_route(main.ImageRouteUpdate(channel='openai_compatible', mode='external'))
            self.assertEqual(saved['routes'], {'codex': 'native', 'openai_compatible': 'external'})
            skill = main.get_capability_skill('image_generation', channel='codex')
            self.assertEqual([op['id'] for op in skill['operations']], ['image.status'])
            skill = main.get_capability_skill('image_generation', channel='openai_compatible')
            self.assertIn('image.generate', [op['id'] for op in skill['operations']])
            self.assertEqual(self.visual.profiles(), profiles)
            with self.assertRaises(ValidationError):
                main.ImageRouteUpdate(channel='codex', mode='automatic')

    async def test_hook_images_attach_only_when_model_sends_a_message(self):
        source = {'conversation_id': 'main', 'hook_decision_id': 7}
        job = await self.visual.import_codex_image(source, self.item, codex_home=self.home)
        self.assertEqual(job['status'], 'succeeded')
        self.assertEqual(json.loads(self.storage.message_by_id(self.reply['id'])['attachments']), [])
        message = self.storage.save_message('main', 'lucien', 'codex', 'assistant', '主动分享', [])
        with self.storage._database() as db:
            attached = self.visual.bind_hook_delivery(message, 7, db)
        self.assertEqual(len(json.loads(attached['attachments'])), 1)

    async def test_cancellation_keeps_the_completed_import_and_delivery(self):
        from threading import Event
        started, release = Event(), Event()
        original = self.visual._import_codex_result
        def delayed(*args, **kwargs):
            started.set()
            release.wait(5)
            original(*args, **kwargs)
        with patch.object(self.visual, '_import_codex_result', delayed):
            task = asyncio.create_task(self.visual.import_codex_image(self.source, self.item, codex_home=self.home))
            self.assertTrue(await asyncio.to_thread(started.wait, 5))
            task.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        attachment, = json.loads(self.storage.message_by_id(self.reply['id'])['attachments'])
        self.assertEqual(self.visual.job(attachment['visual_job'])['status'], 'succeeded')

    async def test_final_reply_keeps_native_image_and_matching_model_context(self):
        from server.replies import ReplyCoordinator
        from server.test_replies import FakeExecutor
        save_image_route(self.storage, 'codex', 'native')
        self.visual.configure(profile=Profile(label='external', base_url='https://mock.test/v1', model='mock'))
        executor = FakeExecutor()
        executor.space_continuity = self.continuity
        contexts = []
        async def reply(conversation, message_id, external, attachments=()):
            contexts.append(external)
            await self.visual.import_codex_image(self.storage.message_by_id(message_id), self.item, codex_home=self.home)
            return {'text': '交付完成', 'route': {'provider_id': 'codex', 'model': 'mock'}}
        coordinator = ReplyCoordinator(self.storage, self.visual.attachments, self.events, executor, reply)
        message = await coordinator.submit('main', 'sienna', 'codex', 'codex', '画图', [])
        await coordinator.wait_idle('main')
        with self.storage._database() as db:
            final = db.execute("SELECT * FROM messages WHERE reply_to_message_id=? AND role='assistant'", (message['id'],)).fetchone()
        self.assertEqual(final['reply_status'], 'succeeded')
        self.assertEqual(len(json.loads(final['attachments'])), 1)
        self.assertIn('原生生图', contexts[0]['turn_data'])
        self.assertIn('外接生图入口已关闭', contexts[0]['application_context'])
