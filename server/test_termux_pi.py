from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from server.integrations import LocalExecutor
from server.termux_pi import pi_model_options
from server.termux_pi_transport import pi_api_transport


class StandalonePiTest(unittest.IsolatedAsyncioTestCase):
    async def test_model_discovery_works_without_memory_storage(self):
        with TemporaryDirectory() as directory:
            executor = LocalExecutor(None, Path(directory) / "settings.json", {
                "openai_compatible": {
                    "base_url": "https://provider.example/v1",
                    "api_key": "fixture-key",
                    "model": "fixture-chat",
                },
            })
            models = await pi_model_options(executor)
        self.assertEqual([model["model"] for model in models], ["fixture-chat"])


class PiApiTransportTest(unittest.IsolatedAsyncioTestCase):
    async def test_local_transport_substitutes_credentials_for_both_protocols(self):
        client_class = httpx.AsyncClient
        for anthropic in (False, True):
            with self.subTest(anthropic=anthropic):
                upstream = []
                stream = b'data: {"test":true}\n\n'

                def handle(request):
                    upstream.append(request)
                    return httpx.Response(200, content=stream, headers={"content-type": "text/event-stream"})

                def client(**kwargs):
                    return client_class(transport=httpx.MockTransport(handle), **kwargs)

                base = "https://provider.example" + ("" if anthropic else "/v1")
                with patch("httpx.AsyncClient", side_effect=client):
                    async with pi_api_transport(base, "upstream-secret", anthropic=anthropic) as (url, token):
                        endpoint = url + ("/v1/messages?beta=true" if anthropic else "/chat/completions")
                        headers = ({"x-api-key": token, "anthropic-beta": "fixture-beta"} if anthropic
                                   else {"authorization": f"Bearer {token}"})
                        async with client_class() as local:
                            self.assertEqual((await local.post(endpoint)).status_code, 404)
                            response = await local.post(endpoint, headers=headers, json={"stream": True})

                self.assertEqual(response.content, stream)
                self.assertEqual(len(upstream), 1)
                self.assertEqual(upstream[0].headers["authorization"], "Bearer upstream-secret")
                if anthropic:
                    self.assertEqual(upstream[0].url.path, "/v1/messages")
                    self.assertEqual(upstream[0].headers["x-api-key"], "upstream-secret")
                    self.assertEqual(upstream[0].headers["anthropic-beta"], "fixture-beta")
                    self.assertEqual(upstream[0].url.params["beta"], "true")
                else:
                    self.assertEqual(upstream[0].url.path, "/v1/chat/completions")
                self.assertNotEqual(token, "upstream-secret")

class PiStreamCompatibilityTest(unittest.TestCase):
    def test_splits_independent_packets_but_preserves_multiline_json(self):
        from server.termux_pi_transport import _normalize_event

        adjacent_packets = [b'data: {"choices":[]}\r\n', b'data: {"choices":[{}]}\r\n', b'\r\n']
        multiline_json = [b'data: {\n', b'data: "choices":[]\n', b'data: }\n', b'\n']
        self.assertEqual(
            _normalize_event(adjacent_packets),
            b'data: {"choices":[]}\n\ndata: {"choices":[{}]}\n\n',
        )
        self.assertEqual(_normalize_event(multiline_json), b"".join(multiline_json))
