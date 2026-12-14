"""Local credential and HTTP-contract checks; never call a live model service."""

import base64
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from PIL import Image

from maas_client import Configuration, ConfigurationError, MaaSClient, ServiceError, load_config, save_config


class MaasTests(unittest.TestCase):
    def config(self):
        return Configuration("https://example.invalid/v2", "fixture-model", "fixture-secret-do-not-print")

    def response(self, body):
        return io.BytesIO(json.dumps(body).encode("utf-8"))

    def test_endpoint_and_secret_validation(self):
        self.assertEqual(self.config().endpoint, "https://example.invalid/v2/chat/completions")
        self.assertNotIn(self.config().api_key, repr(self.config()))
        self.assertNotIn(self.config().api_key, json.dumps(self.config().public_status()))
        for endpoint in ("http://example.invalid/v2", "https://key@example.invalid/v2",
                         "https://example.invalid/v2?key=secret", "https://example.invalid/v2#fragment",
                         "https://example.invalid:8443/v2", "https://exa\nmple.invalid/v2"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ConfigurationError):
                Configuration(endpoint, "fixture-model", "fixture-key")
        with self.assertRaises(ConfigurationError):
            Configuration("https://example.invalid/v2", "fixture-model", "key\r\ninjected")

    def test_environment_requires_complete_configuration(self):
        with self.assertRaises(ConfigurationError):
            load_config(environ={"XIAZI_MAAS_API_KEY": "fixture-key"})
        config = load_config(environ={"XIAZI_MAAS_URL": "https://example.invalid/v2",
                                     "XIAZI_MAAS_MODEL": "fixture-model", "XIAZI_MAAS_API_KEY": "fixture-key"})
        self.assertEqual(config.model, "fixture-model")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_dpapi_roundtrip_keeps_plaintext_key_outside_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "maas.json"
            configuration = self.config()
            save_config(configuration, path)
            stored = path.read_text(encoding="utf-8")
            self.assertNotIn(configuration.api_key, stored)
            self.assertEqual(load_config(path, environ={}), configuration)
            self.assertEqual(len(list(Path(directory).iterdir())), 1)
            payload = json.loads(stored)
            payload["key_protected"] = "invalid-protected-value"
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ConfigurationError):
                load_config(path, environ={})

    def test_single_capped_request_and_contract(self):
        opener = Mock()
        client = MaaSClient(self.config(), opener=opener)
        opener.open.assert_not_called()
        opener.open.return_value = self.response({"choices": [{"message": {"content": "OK"}}],
                                                  "usage": {"prompt_tokens": 5, "completion_tokens": 1,
                                                            "total_tokens": 6, "untrusted_extra": "discard"}})
        result = client.complete([{"role": "user", "content": "请只回复OK。"}], max_tokens=32)
        opener.open.assert_called_once()
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + self.config().api_key)
        self.assertEqual(json.loads(request.data)["max_tokens"], 32)
        self.assertFalse(json.loads(request.data)["stream"])
        self.assertEqual(result["content"], "OK")
        self.assertNotIn("untrusted_extra", result["usage"])

    def test_no_retry_or_raw_error_echo(self):
        for error in (HTTPError("https://example.invalid/v2", 401, "fixture-secret-do-not-print", {},
                                io.BytesIO(b"fixture-secret-do-not-print")),
                      HTTPError("https://example.invalid/v2", 302, "redirect", {"Location": "https://other.invalid"}, io.BytesIO()),
                      URLError("fixture-secret-do-not-print")):
            opener = Mock()
            opener.open.side_effect = error
            with self.assertRaises(ServiceError) as failure:
                MaaSClient(self.config(), opener).complete([{"role": "user", "content": "test"}])
            self.assertNotIn(self.config().api_key, str(failure.exception))
            opener.open.assert_called_once()

    def test_reject_invalid_or_oversized_response(self):
        for response in (self.response({"choices": []}), self.response({"choices": [{"message": {"content": ""}}]}),
                         io.BytesIO(b"x" * 262145)):
            opener = Mock()
            opener.open.return_value = response
            with self.assertRaises(ServiceError):
                MaaSClient(self.config(), opener).complete([{"role": "user", "content": "test"}])

    def test_invalid_input_never_calls_api(self):
        opener = Mock()
        client = MaaSClient(self.config(), opener)
        for messages in ([], [{"role": "user", "content": "x" * 24001}], [{"role": "tool", "content": "x"}],
                         [{"role": "user", "content": [{"type": "image_url"}]}]):
            with self.assertRaises(ValueError):
                client.complete(messages)
        with self.assertRaises(ValueError):
            client.complete([{"role": "user", "content": "test"}], max_tokens=0)
        opener.open.assert_not_called()

    def test_image_request_preserves_pixels_and_bounds_tokens_and_timeout(self):
        stream = io.BytesIO()
        Image.new('RGB', (24, 18), 'red').save(stream, 'PNG')
        url = 'data:image/png;base64,' + base64.b64encode(stream.getvalue()).decode('ascii')
        messages = [{'role': 'user', 'content': [{'type': 'text', 'text': '比较字形'},
                    {'type': 'image_url', 'image_url': {'url': url}}]}]
        opener = Mock()
        opener.open.return_value = self.response({'choices': [{'message': {'content': 'OK'}}]})
        config = Configuration('https://example.invalid/v2', 'deepseek-v4-fixture', 'fixture-key')
        client = MaaSClient(config, opener)
        client.complete(messages, max_tokens=1800)
        body = json.loads(opener.open.call_args.args[0].data)
        self.assertEqual(body['messages'], messages)
        self.assertEqual(body['max_tokens'], 1800)
        self.assertEqual(body['thinking'], {'type': 'disabled'})
        self.assertEqual(opener.open.call_args.kwargs['timeout'], 60)
        opener.reset_mock()
        with self.assertRaises(ValueError):
            client.complete(messages, max_tokens=4097)
        opener.open.assert_not_called()

    def test_remote_malformed_oversized_or_excessive_images_never_call_api(self):
        opener = Mock()
        client = MaaSClient(self.config(), opener)
        valid = 'data:image/jpeg;base64,' + base64.b64encode(b'\xff\xd8\xfffixture').decode('ascii')
        for url in ('https://example.invalid/image.jpg', 'data:image/png;base64,%%%%',
                    'data:image/png;base64,' + base64.b64encode(b'not an image').decode('ascii'),
                    'data:image/png;base64,' + 'a' * (2 * 1024 * 1024 + 1)):
            with self.subTest(url_prefix=url[:40]), self.assertRaises(ValueError):
                client.complete([{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': url}}]}])
        with self.assertRaises(ValueError):
            client.complete([{'role': 'user', 'content': [
                {'type': 'image_url', 'image_url': {'url': valid}} for _ in range(5)]}])
        opener.open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
