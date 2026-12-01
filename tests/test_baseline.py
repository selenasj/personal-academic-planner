import json
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from pathlib import Path
from unittest.mock import patch

from planner.baseline import baseline_chat
from planner._provider import RunError
from planner.core import Problem, digest
from server import Server


class BaselineChatTests(unittest.TestCase):
    @staticmethod
    def clarification(*questions):
        return json.dumps({'mode':'clarification','questions':list(questions),'proposal':None})

    def test_invalid_conversation_is_rejected_before_model_use(self):
        with self.assertRaises(Problem):
            baseline_chat([{'role':'assistant','content':'Invent a plan'}])
        with self.assertRaises(Problem):
            baseline_chat([{'role':'user','content':'One'},{'role':'user','content':'Two'}])

    def test_model_receives_synthetic_profile_without_evaluator_answers(self):
        captured=[]
        class FakeRouter:
            def __init__(self,key):self.key=key
            def complete(self,payload):
                captured.append(payload)
                return {'choices':[{'message':{'content':BaselineChatTests.clarification('Which date is unavailable?')}}],
                        'usage':{'total_tokens':10}}
        with (patch('planner.baseline.load_config',return_value=('test-key','z-ai/glm-5.3-flash')),
              patch('planner.baseline.OpenRouter',FakeRouter)):
            result=baseline_chat([{'role':'user','content':'I cannot study on Wednesday evening.'}])
        self.assertEqual(result['source'],'live_model_python_verified')
        self.assertFalse(result['saved_to_planner'])
        self.assertEqual(result['verification']['status'],'not_applicable')
        self.assertIn('no newly calculated schedule facts',result['reply'])
        self.assertEqual(captured[0]['messages'][-1]['content'],'I cannot study on Wednesday evening.')
        self.assertEqual(captured[0]['reasoning'],{'effort':'low'})
        self.assertEqual(captured[0]['max_tokens'],12000)
        self.assertEqual(captured[0]['response_format']['type'],'json_schema')
        self.assertTrue(captured[0]['response_format']['json_schema']['strict'])
        self.assertEqual(captured[0]['provider'],{'require_parameters':True})
        system=captured[0]['messages'][0]['content']
        self.assertIn('BASELINE_V1',system)
        self.assertNotIn('expected_results.json',system)
        self.assertNotIn('required_direct_affected_session_ids',system)

    def test_valid_complete_candidate_is_recalculated_and_rendered_by_python(self):
        from planner.core import load_dataset
        _,approved=load_dataset();sessions=json.loads(json.dumps(approved['sessions']))
        ps07=next(s for s in sessions if s['session_id']=='PS07')
        ps07.update({'date':'2026-10-23','start_time':'20:00','end_time':'22:00'})
        envelope={'mode':'proposal','questions':[],'proposal':{
            'availability_change':None,'new_task':None,
            'preference':{'type':'course_day_preference','course_id':'AI101','preferred_days':['Saturday','Sunday']},
            'plan':{'sessions':sessions},
            'explanation':['The model claims anything it likes; this must not appear.']}}
        fake={'choices':[{'message':{'content':json.dumps(envelope)}}]}
        with (patch('planner.baseline.load_config',return_value=('test-key','z-ai/glm-5.3-flash')),
              patch('planner.baseline.OpenRouter.complete',return_value=fake)):
            result=baseline_chat([{'role':'user','content':'Prefer weekends.'}])
        self.assertTrue(result['verification']['python_verified'])
        self.assertEqual(result['verification']['status'],'passed')
        self.assertEqual(result['verification']['weekly_hours'],{'2026-10-12':8.0,'2026-10-19':15.0,'2026-10-26':10.0})
        self.assertEqual(result['verification']['changed_session_ids'],['PS07'])
        self.assertIn('PS07 · added or changed · AI101 · Project Prototype',result['reply'])
        self.assertIn('Python-recalculated weekly study hours',result['reply'])
        self.assertNotIn('claims anything',result['reply'])

    def test_deadline_and_availability_errors_are_recomputed_not_repeated(self):
        from planner.core import load_dataset
        _,approved=load_dataset()
        cases=[
            ({'date':'2026-10-20','start_time':'09:00','end_time':'11:00'},'Ends after the deadline'),
            ({'date':'2026-10-18','start_time':'13:00','end_time':'15:00'},'Outside available time'),
        ]
        for replacement,expected in cases:
            with self.subTest(expected=expected):
                sessions=json.loads(json.dumps(approved['sessions']))
                ps01=next(s for s in sessions if s['session_id']=='PS01');ps01.update(replacement)
                envelope={'mode':'proposal','questions':[],'proposal':{
                    'availability_change':None,'new_task':None,
                    'preference':{'type':'course_day_preference','course_id':'AI101','preferred_days':['Saturday','Sunday']},
                    'plan':{'sessions':sessions},'explanation':['Model says this is valid.']}}
                fake={'choices':[{'message':{'content':json.dumps(envelope)}}]}
                with (patch('planner.baseline.load_config',return_value=('test-key','z-ai/glm-5.3-flash')),
                      patch('planner.baseline.OpenRouter.complete',return_value=fake)):
                    result=baseline_chat([{'role':'user','content':'Prefer weekends.'}])
                self.assertEqual(result['verification']['status'],'failed')
                self.assertTrue(any(expected in error for error in result['verification']['errors']))
                self.assertNotIn('Model says this is valid',result['reply'])

    def test_new_assignment_candidate_is_rebuilt_and_validated_with_python(self):
        from copy import deepcopy
        from planner.core import generate_plan,load_dataset
        inputs,_=load_dataset();proposed_inputs=deepcopy(inputs)
        new_task={'task_id':'NEW_AI101','course_id':'AI101','title':'New AI101 Assignment',
                  'type':'Assignment','deadline':'2026-10-24 17:00','estimated_hours':4,
                  'progress_percent':0,'priority':'Medium','status':'Not Started'}
        proposed_inputs['tasks'].append(new_task)
        plan=generate_plan(proposed_inputs)
        envelope={'mode':'proposal','questions':[],'proposal':{
            'availability_change':None,'new_task':new_task,'preference':None,
            'plan':{'sessions':plan['sessions']},'explanation':['Unverified model arithmetic.']}}
        fake={'choices':[{'message':{'content':json.dumps(envelope)}}]}
        with (patch('planner.baseline.load_config',return_value=('test-key','z-ai/glm-5.3-flash')),
              patch('planner.baseline.OpenRouter.complete',return_value=fake)):
            result=baseline_chat([{'role':'user','content':'Add the new assignment.'}])
        self.assertEqual(result['verification']['status'],'passed')
        self.assertEqual(result['verification']['change_type'],'new_task')
        self.assertEqual(result['verification']['weekly_hours'],{'2026-10-12':13.0,'2026-10-19':15.0,'2026-10-26':9.0})
        self.assertIn('AI101 · New AI101 Assignment',result['reply'])
        self.assertNotIn('Unverified model arithmetic',result['reply'])

    def test_invalid_candidate_is_withheld_with_python_errors(self):
        from planner.core import load_dataset
        _,approved=load_dataset();sessions=json.loads(json.dumps(approved['sessions']))
        sessions[0]['task_id']='UNKNOWN'
        envelope={'mode':'proposal','questions':[],'proposal':{
            'availability_change':None,'new_task':None,
            'preference':{'type':'course_day_preference','course_id':'AI101','preferred_days':['Saturday','Sunday']},
            'plan':{'sessions':sessions},'explanation':['This invalid plan is perfect.']}}
        fake={'choices':[{'message':{'content':json.dumps(envelope)}}]}
        with (patch('planner.baseline.load_config',return_value=('test-key','z-ai/glm-5.3-flash')),
              patch('planner.baseline.OpenRouter.complete',return_value=fake)):
            result=baseline_chat([{'role':'user','content':'Prefer weekends.'}])
        self.assertEqual(result['verification']['status'],'failed')
        self.assertIn('Python verification failed',result['reply'])
        self.assertNotIn('invalid plan is perfect',result['reply'])

    def test_unstructured_model_prose_is_never_shown(self):
        fake={'choices':[{'message':{'content':'Move PS07 to Friday and trust me.'}}]}
        with (patch('planner.baseline.load_config',return_value=('test-key','z-ai/glm-5.3-flash')),
              patch('planner.baseline.OpenRouter.complete',return_value=fake)):
            with self.assertRaises(Problem) as caught:
                baseline_chat([{'role':'user','content':'Move it.'}])
        self.assertEqual(caught.exception.status,502)
        self.assertIn('structured for Python verification',str(caught.exception))

    def test_simulated_provider_failure_returns_explicit_error_without_reply(self):
        with (patch('planner.baseline.load_config',return_value=('test-key','z-ai/glm-5.3-flash')),
              patch('planner.baseline.OpenRouter.complete',side_effect=RunError('Network request failed or timed out. No automatic retry was made.'))):
            with self.assertRaises(Problem) as caught:
                baseline_chat([{'role':'user','content':'Plan my week.'}])
        self.assertEqual(caught.exception.status,503)
        self.assertIn('No automatic retry',str(caught.exception))


class BaselineHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.server=Server(0,Path(self.tmp.name))
        self.worker=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.worker.start()

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.worker.join();self.tmp.cleanup()

    def test_baseline_page_and_read_only_chat_endpoint(self):
        with urllib.request.urlopen(self.server.origin+'/baseline',timeout=10) as response:
            page=response.read().decode()
        self.assertIn('Basic Chat Planner',page)
        self.assertIn(self.server.token,page)
        self.assertNotIn('BASELINE_CONFIGURED',page)
        before=digest(self.server.store.state)
        body=json.dumps({'messages':[{'role':'user','content':'Plan my week.'}]}).encode()
        request=urllib.request.Request(self.server.origin+'/api/baseline_chat',data=body,
            headers={'Content-Type':'application/json','X-Planner-Token':self.server.token})
        with patch('server.baseline_chat',return_value={'reply':'A text response.','source':'live_model','saved_to_planner':False}):
            with urllib.request.urlopen(request,timeout=10) as response:
                reply=json.load(response)
        self.assertEqual(reply['reply'],'A text response.')
        self.assertEqual(digest(self.server.store.state),before)

    def test_unconfigured_model_error_does_not_change_planner_state(self):
        before=digest(self.server.store.state)
        body=json.dumps({'messages':[{'role':'user','content':'Plan my week.'}]}).encode()
        request=urllib.request.Request(self.server.origin+'/api/baseline_chat',data=body,
            headers={'Content-Type':'application/json','X-Planner-Token':self.server.token})
        with patch('planner.baseline.load_config',side_effect=RunError('Model key missing.')):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request,timeout=10)
        self.assertEqual(caught.exception.code,503)
        self.assertIn('Model key missing.',caught.exception.read().decode())
        self.assertEqual(digest(self.server.store.state),before)


if __name__=='__main__':unittest.main()
