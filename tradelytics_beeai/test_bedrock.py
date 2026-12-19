"""Bedrock request shaping. No network calls."""
import json
import unittest
from bedrock_llm import BedrockRuntime, BedrockSettings, extract_json_text, to_converse


class BedrockTests(unittest.IsolatedAsyncioTestCase):
    def test_merges_consecutive_user_turns_and_appends_schema(self):
        system, turns = to_converse(
            [
                {"role": "system", "content": "Be precise."},
                {"role": "user", "content": "payload"},
                {"role": "user", "content": "decide"},
            ],
            {"type": "object"},
        )
        self.assertEqual(system, [{"text": "Be precise."}])
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["role"], "user")
        self.assertIn("payload", turns[0]["content"][0]["text"])
        self.assertIn("decide", turns[0]["content"][0]["text"])
        self.assertIn('"type": "object"', turns[0]["content"][0]["text"])

    def test_extracts_fenced_json(self):
        text = extract_json_text('```json\n{"answer": "ok"}\n```')
        self.assertEqual(json.loads(text), {"answer": "ok"})

    def test_extracts_json_with_trailing_comma(self):
        text = extract_json_text('{"answer": "ok",}')
        self.assertEqual(json.loads(text), {"answer": "ok"})

    async def test_generate_waits_for_converse(self):
        class FakeClient:
            def converse(self, **request):
                self.request = request
                return {"output": {"message": {"content": [{"text": '{"answer": "done"}'}]}}}

        client = FakeClient()
        settings = BedrockSettings("us-east-1", "anthropic.claude-3-haiku-20240307-v1:0", 256, 30, 6)
        result = await BedrockRuntime(settings, client).generate(
            [{"role": "user", "content": "hello"}],
            {"type": "object"},
        )
        self.assertEqual(json.loads(result)["answer"], "done")
        self.assertEqual(client.request["modelId"], settings.model_id)
        self.assertEqual(client.request["inferenceConfig"]["maxTokens"], 256)


if __name__ == "__main__":
    unittest.main()
