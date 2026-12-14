import unittest

from guardian.contracts import ModelUnavailable
from guardian.model.base import parse_model_json
from guardian.model.mock import MockModelProvider
from guardian.model.openai_compat import OpenAICompatibleProvider
from guardian.model.workers_ai import WorkersAIProvider


class JsonEnvelopeTests(unittest.TestCase):
    def test_valid_envelope(self):
        reply, call = parse_model_json(
            '{"reply_fa": "سلام", "tool": {"name": "status", "arguments": {}}}')
        self.assertEqual(reply, "سلام")
        self.assertEqual(call.name, "status")

    def test_no_tool(self):
        reply, call = parse_model_json('{"reply_fa": "فقط پاسخ", "tool": null}')
        self.assertEqual(reply, "فقط پاسخ")
        self.assertIsNone(call)

    def test_markdown_fence_is_tolerated(self):
        reply, _ = parse_model_json('```json\n{"reply_fa": "ok", "tool": null}\n```')
        self.assertEqual(reply, "ok")

    def test_invalid_output_raises(self):
        for raw in ("", "not json at all", "[1,2,3]", '{"tool": 5}'):
            with self.subTest(raw=raw):
                with self.assertRaises(ModelUnavailable):
                    parse_model_json(raw)

    def test_bad_arguments_raise(self):
        with self.assertRaises(ModelUnavailable):
            parse_model_json('{"reply_fa": "x", "tool": {"name": "status", "arguments": []}}')


class MockProviderTests(unittest.TestCase):
    def test_health_toggle(self):
        self.assertTrue(MockModelProvider().health()[0])
        self.assertFalse(MockModelProvider(healthy=False).health()[0])

    def test_intent_mapping(self):
        from guardian.contracts import ModelMessage, ModelRequest

        def call_for(text):
            response = MockModelProvider().generate(
                ModelRequest(messages=[ModelMessage("user", text)]))
            return response.tool_call.name if response.tool_call else None

        self.assertEqual(call_for("وضعیت چطور است؟"), "status")
        self.assertEqual(call_for("رژیم بازار چیست؟"), "market_regime")
        self.assertEqual(call_for("استراتژی‌ها را نشان بده"), "list_strategies")
        self.assertEqual(call_for("ممیزی را ببین"), "audit_tail")
        self.assertIsNone(call_for("سلام دوست من"))


class ProviderSafetyTests(unittest.TestCase):
    def test_openai_adapter_without_base_url_is_unhealthy(self):
        provider = OpenAICompatibleProvider(base_url="", api_key="", model="m")
        self.assertFalse(provider.health()[0])
        with self.assertRaises(ModelUnavailable):
            provider.generate(_request())

    def test_workers_ai_requires_configuration(self):
        provider = WorkersAIProvider(account_id="", api_token="", model="")
        self.assertFalse(provider.health()[0])
        with self.assertRaises(ModelUnavailable):
            provider.generate(_request())

    def test_workers_ai_response_shapes(self):
        self.assertEqual(WorkersAIProvider._text_from({"response": "hi"}), "hi")
        self.assertEqual(
            WorkersAIProvider._text_from({"choices": [{"message": {"content": "yo"}}]}), "yo")
        with self.assertRaises(ModelUnavailable):
            WorkersAIProvider._text_from({"unexpected": 1})

    def test_unreachable_endpoint_raises_unavailable(self):
        provider = OpenAICompatibleProvider(base_url="http://127.0.0.1:9", api_key="",
                                            model="m", timeout_s=0.2)
        with self.assertRaises(ModelUnavailable):
            provider.generate(_request())


class PassiveSecurityTests(unittest.TestCase):
    def test_allowlist_is_enforced_before_network(self):
        from guardian.security.passive import allowed, probe_url
        self.assertTrue(allowed("https://guardian.example.com/api", ("guardian.example.com",)))
        self.assertFalse(allowed("https://other.example.com", ("guardian.example.com",)))
        result = probe_url("https://other.example.com", ("guardian.example.com",))
        self.assertFalse(result["ok"])
        self.assertEqual(result["findings"], [])

    def test_missing_headers_are_reported(self):
        from guardian.security.passive import analyze_headers
        findings = analyze_headers({"server": "nginx/1.0"})
        checks = {f.check for f in findings}
        self.assertIn("header:content-security-policy", checks)
        self.assertIn("header:server", checks)

    def test_strong_headers_are_accepted(self):
        from guardian.security.passive import analyze_headers
        findings = analyze_headers({
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'self'",
            "Referrer-Policy": "no-referrer",
            "Strict-Transport-Security": "max-age=31536000",
        })
        self.assertEqual([f for f in findings if f.severity in ("high", "critical")], [])


def _request():
    from guardian.contracts import ModelMessage, ModelRequest
    return ModelRequest(messages=[ModelMessage("user", "hi")])


if __name__ == "__main__":
    unittest.main()
