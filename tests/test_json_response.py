import unittest
from typing import Any

from websplitter.json_response import parse_json_object


class JsonResponseTests(unittest.TestCase):
    def test_parses_plain_and_fenced_json_objects(self):
        self.assertEqual(parse_json_object('{"answer": "yes"}'), {"answer": "yes"})
        self.assertEqual(parse_json_object('```JSON\n{"answer": "yes"}\n```'), {"answer": "yes"})

    def test_rejects_non_text_and_non_object_responses(self):
        non_text_response: Any = None
        with self.assertRaises(TypeError):
            parse_json_object(non_text_response)
        with self.assertRaises(TypeError):
            parse_json_object('["not", "an", "object"]')


if __name__ == "__main__":
    unittest.main()
