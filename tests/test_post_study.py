import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from planner import agent
from planner.baseline import baseline_chat
from planner.core import Problem, Store, digest, validate_plan
from planner.intent import interpret_intent
from server import Server


ROOT = Path(__file__).resolve().parent.parent
WEEKENDS = {'type':'course_day_preference','course_id':'AI101','preferred_days':['Saturday','Sunday']}


class ParticipantRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, action, **data):
        return self.store.mutate(action, {'state_version':self.store.state['state_version'], **data})

    def test_p01_chinese_task_a_parses_once_without_model(self):
        message = '我不能在2026年10月21日周三晚上的7点至10点进行学习，只有这一天不行'
        with patch.object(agent, 'load_config', side_effect=agent.RunError('missing')):
            result = agent.interpret_change(message, 'zh')
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['change'], {'kind':'unavailable','date':'2026-10-21',
                         'start_time':'19:00','end_time':'22:00','temporary':True})

    def test_p02_exact_english_deadline_is_recognized_and_only_hours_are_missing(self):
        message = 'I need a plan for a new AI101 assignment on Wednesday, 28 October 2026 at 11:59 pm.'
        state = self.store.state
        result = interpret_intent(message, state['inputs'], state['memory'])
        self.assertEqual(result['known']['deadline'], '2026-10-28 23:59')
        self.assertEqual([q['field'] for q in result['questions']], ['estimated_hours'])

    def test_p03_new_assignment_in_availability_box_routes_to_correct_flow(self):
        result = agent.interpret_change('I need a plan for a new AI101 assignment soon.', 'en')
        self.assertEqual((result['status'], result['route'], result['kind']),
                         ('wrong_entry','assistant','new_task'))
        self.assertEqual(result['missing_fields'], ['deadline','estimated_hours'])

    def test_new_task_clarification_names_every_missing_field(self):
        state = self.store.state
        result = interpret_intent('I need a plan for a new AI101 assignment soon.',
                                  state['inputs'], state['memory'])
        self.assertEqual({q['field'] for q in result['questions']},
                         {'deadline','estimated_hours'})
        self.assertIn('deadline', result['questions'][0]['question'].lower())
        self.assertIn('hours', result['questions'][1]['question'].lower())

    def test_each_browser_session_has_an_independent_store(self):
        server = Server.__new__(Server)
        root = Path(self.tmp.name)
        server.runtime = root
        server.store = Store(root/'default')
        server.stores = {}
        a = server.store_for('a'*16)
        b = server.store_for('b'*16)
        a.state['inputs']['tasks'][0]['title'] = 'session A only'
        self.assertNotEqual(a.state['inputs']['tasks'][0]['title'], b.state['inputs']['tasks'][0]['title'])
        self.assertIs(a, server.store_for('a'*16))

    def test_recommended_strategy_is_explicit_and_all_options_python_validated(self):
        change={'kind':'unavailable','date':'2026-10-21','start_time':'19:00','end_time':'22:00','temporary':True}
        self.call('propose_change', request_text='Task A', change=change, source='local_rule')
        proposal = self.store.state['change_proposal']
        recommended = [o for o in proposal['options'] if o['recommended']]
        self.assertEqual([o['strategy_id'] for o in recommended], ['minimal'])
        self.assertTrue(recommended[0]['recommendation_reason'])
        for option in proposal['options']:
            self.assertTrue(validate_plan(option['plan'], proposal['proposed_inputs'])['valid'])

    def test_other_course_lock_blocks_unacceptable_memory_approval_with_reason(self):
        before = digest(self.store.state['memory'])
        self.call('propose_memory', candidate=WEEKENDS, request_text='weekends', lock_other_courses=True)
        proposal = self.store.state['memory_proposal']
        self.assertFalse(proposal['impact']['scope_lock_feasible'])
        self.assertEqual(proposal['impact']['other_courses_moved'], ['DS202'])
        with self.assertRaisesRegex(Problem, 'cannot satisfy'):
            self.call('approve_memory', proposal_id=proposal['proposal_id'])
        self.assertEqual(digest(self.store.state['memory']), before)

    def test_frontend_contains_draft_persistence_control_and_language_guards(self):
        app = (ROOT/'static/app.js').read_text()
        i18n = (ROOT/'static/i18n.js').read_text()
        for marker in ('sessionStorage','planner-session-id','saveDraft','Modify suggestion',
                       'Preferred study days','Remaining buffer','System-verified facts'):
            self.assertIn(marker, app + i18n)
        self.assertIn("closest('script,style,textarea", i18n)
        self.assertIn('Translate current input', app)
        self.assertIn('当前排程器若不移动', i18n)
        self.assertIn('已启用其他课程锁定，请检查可行性结果。', i18n)
        self.assertIn('你可以修改后重新提交。', i18n)

    def test_baseline_stays_read_only_and_receives_python_validation(self):
        class Fake:
            def __init__(self, _): pass
            def complete(self, payload):
                content = payload['messages'][0]['content']
                self_test.payload = content
                return {'choices':[{'message':{'content':json.dumps({'mode':'clarification','questions':['What changed?'],'proposal':None})}}]}
        self_test = self
        with patch('planner.baseline.load_config', return_value=('key','model')), \
             patch('planner.baseline.OpenRouter', Fake):
            result = baseline_chat([{'role':'user','content':'Task A'}])
        self.assertIn('python_verified_approved_plan', self.payload)
        self.assertTrue(result['reply'].endswith('This chat can propose changes, but it cannot save or apply them.'))
        self.assertFalse(result['saved_to_planner'])


if __name__ == '__main__':
    unittest.main()
