import unittest
from unittest.mock import patch

from planner.agent import interpret_change
from planner.baseline import _response_format
from planner._provider import RunError


class PublicBoundaryTests(unittest.TestCase):
    def test_basic_chat_uses_a_strict_json_schema(self):
        response_format = _response_format()
        self.assertEqual(response_format['type'], 'json_schema')
        self.assertTrue(response_format['json_schema']['strict'])
        self.assertFalse(response_format['json_schema']['schema']['additionalProperties'])

    def test_interactive_planner_can_use_a_checked_local_rule(self):
        message = ('I cannot study on Wednesday, 21 October 2026, from '
                   '7 pm to 10 pm. This is only for that date.')
        with patch('planner.agent.load_config', side_effect=RunError('not configured')):
            result = interpret_change(message)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['source'], 'local_rule')
        self.assertEqual(result['change']['date'], '2026-10-21')
        self.assertEqual(result['change']['start_time'], '19:00')
        self.assertEqual(result['change']['end_time'], '22:00')


if __name__ == '__main__':
    unittest.main()
