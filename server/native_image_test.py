"""One isolated, user-requested Codex image test, without a chat thread."""
import asyncio
from contextlib import aclosing
import json
import time

from server.codex_app_server import stream_codex_app_server
from server.codex_chat import _CHAT_HOME, _PROJECT_ROOT, build_chat_environment, build_policy_command, codex_route
from server.model_calls import ModelAttempt, call_scope


_POLICY = (
    "这是用户从图像设置发起的一次原生生图测试。按测试提示词创作一张图片；"
    "提供参考图片时按其修改。使用当前渠道原生生图，不调用外接服务。"
    "工具不可用或执行失败时如实说明，不再次发起生图。"
)


async def run_native_test(service, job_id):
    row = service.job(job_id)
    request = json.loads(row['request_data'])
    model = json.loads(row['profile_snapshot'])['model']
    submitted = False
    try:
        command = build_policy_command(_POLICY, bounded_connection_retries=True)
        command[-2:-2] = ['-c', 'features.image_generation=true']
        with call_scope('image_test', related_id=job_id, storage=service.storage):
            with ModelAttempt(service.storage, codex_route(model)) as attempt:
                service.update(job_id, status='submitting', submission_state='submitting', submitted_at=time.time())
                events = stream_codex_app_server(
                    command, env=build_chat_environment(), cwd=str(_PROJECT_ROOT), model=model,
                    prompt=request['prompt'], image_paths=[ref['path'] for ref in request['references']],
                    reasoning_summary='auto',
                )
                async with aclosing(events):
                    async for event in events:
                        if event.kind == 'request_dispatching':
                            submitted = True
                            attempt.submitted()
                        elif event.kind == 'request_submitted':
                            attempt.accepted()
                            service.update(job_id, status='processing', submission_state='accepted')
                        elif event.kind == 'usage':
                            attempt.observe_usage(event.turn_usage or event.usage)
                        elif event.kind == 'image_generated':
                            await service.import_codex_test_result(job_id, event.image, codex_home=_CHAT_HOME)
                            attempt.response()
                            return
                        elif event.kind == 'completed':
                            attempt.response()
                            detail = (event.final_agent_text or event.text).strip()[:600]
                            service.finish(service.job(job_id), 'failed',
                                           '本轮未返回原生图片；不会改用外接服务' + ('：' + detail if detail else ''))
                            return
                raise RuntimeError('Codex stream ended before completion')
    except asyncio.CancelledError:
        if service.job(job_id)['status'] not in ('succeeded', 'failed', 'download_failed'):
            service.finish(service.job(job_id), 'unknown' if submitted else 'interrupted',
                           '原生测试已中断；不会自动重新生图', submission_state='unknown' if submitted else 'not_submitted')
        raise
    except Exception as error:
        service.finish(service.job(job_id), 'unknown' if submitted else 'failed',
                       f'原生测试未完成（{type(error).__name__}）；不会重新生图或切换服务',
                       submission_state='unknown' if submitted else 'not_submitted')
