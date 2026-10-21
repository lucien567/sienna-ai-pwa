"""Regression tests for streaming provider parsing and cache reporting."""
import io
import unittest
from unittest.mock import patch

from server.integrations import LocalExecutor, ProviderError


class StreamParsingTest(unittest.TestCase):
    def test_openai_chunks_complete(self):
        data = (
            b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":" world"}}]}\n\n'
            b'data: [DONE]\n\n'
        )
        pieces = []
        with patch("server.integrations.urlopen", return_value=io.BytesIO(data)):
            text, usage = LocalExecutor._stream_api_response(
                "https://example.invalid/v1/chat/completions", {}, {"model": "demo"},
                False, pieces.append,
            )
        self.assertEqual(text, "Hello world")
        self.assertEqual(pieces, ["Hello", " world"])
        self.assertEqual(usage, {})

    def test_anthropic_chunks_and_usage(self):
        data = (
            b'event: message_start\n'
            b'data: {"type":"message_start","message":{"usage":{"input_tokens":8,"cache_read_input_tokens":4}}}\n\n'
            b'event: content_block_delta\n'
            b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hi"}}\n\n'
            b'event: message_stop\n'
            b'data: {"type":"message_stop"}\n\n'
        )
        pieces = []
        with patch("server.integrations.urlopen", return_value=io.BytesIO(data)):
            text, usage = LocalExecutor._stream_api_response(
                "https://example.invalid/v1/messages", {}, {"model": "demo"},
                True, pieces.append,
            )
        self.assertEqual(text, "Hi")
        self.assertEqual(usage["cache_read_input_tokens"], 4)

    def test_truncated_stream_rejected(self):
        data = b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
        with patch("server.integrations.urlopen", return_value=io.BytesIO(data)):
            with self.assertRaises(ProviderError):
                LocalExecutor._stream_api_response(
                    "https://example.invalid/v1/chat/completions", {}, {"model": "demo"},
                    False, lambda _: None,
                )


if __name__ == "__main__":
    unittest.main()
