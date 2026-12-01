import json
import tempfile
import threading
import unittest
import urllib.request
from copy import deepcopy
from pathlib import Path

from planner.core import Store, Problem, digest, recommend_course, validate_plan
from planner.intent import interpret_intent
from server import Server


WEEKENDS = {'type':'course_day_preference','course_id':'AI101','preferred_days':['Saturday','Sunday']}
WEEKDAYS = {'type':'course_day_preference','course_id':'AI101','preferred_days':['Monday','Tuesday','Wednesday','Thursday','Friday']}


class IntentAndMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.store=Store(self.tmp.name)

    def tearDown(self): self.tmp.cleanup()

    def call(self,action,**data):
        return self.store.mutate(action,{'state_version':self.store.state['state_version'],**data})

    def intent(self,message,answers=None):
        s=self.store.state
        return interpret_intent(message,s['inputs'],s['memory'],answers)

    def save_weekends(self):
        self.call('propose_memory',candidate=WEEKENDS,request_text='For future plans, remember AI101 weekends.')
        p=deepcopy(self.store.state['memory_proposal'])
        self.call('approve_memory',proposal_id=p['proposal_id'])
        return self.store.state['memory'][0]

    def test_new_task_asks_for_deadline_and_workload_then_hands_off_reviewable_task(self):
        message='I need a plan for a new AI101 assignment soon.'
        result=self.intent(message)
        self.assertEqual(result['status'],'needs_clarification')
        self.assertEqual({q['field'] for q in result['questions']},{'deadline','estimated_hours'})
        ready=self.intent(message,{'deadline':'2026-10-24T17:00','estimated_hours':'4'})
        self.assertEqual(ready['status'],'ready')
        self.assertEqual(ready['task']['task_id'],'T09')
        self.assertEqual(ready['task']['deadline'],'2026-10-24 17:00')
        self.assertEqual(ready['task']['estimated_hours'],4)
        self.assertEqual(len(self.store.state['inputs']['tasks']),8)

    def test_session_limit_asks_hard_soft_and_scope_without_saving_a_rule(self):
        message='I do not want any single study session to exceed two hours.'
        result=self.intent(message)
        self.assertEqual({q['field'] for q in result['questions']},{'strength','scope'})
        ready=self.intent(message,{'strength':'hard','scope':'this_plan'})
        self.assertEqual((ready['value_hours'],ready['strength'],ready['scope']),(2,'hard','this_plan'))
        self.assertEqual(self.store.state['memory'],[])
        self.assertEqual(self.store.state['inputs']['preferences']['preferences'][1]['value_hours'],2)

    def test_temporary_request_never_becomes_long_term_memory(self):
        message='I cannot study on Friday, 23 October 2026, from 7 pm to 10 pm. This is only for that date; do not remember it as a recurring preference.'
        self.assertEqual(self.intent(message)['status'],'temporary')
        self.assertEqual(self.store.state['memory'],[])

    def test_memory_proposal_reject_and_approve_are_distinct(self):
        message='For future plans, remember that I prefer AI101 study on weekends when feasible.'
        result=self.intent(message)
        self.assertEqual(result['status'],'memory_proposal')
        approved_before=digest(self.store.state['approved'])
        self.call('propose_memory',candidate=result['candidate'],request_text=message)
        p=self.store.state['memory_proposal']
        self.assertEqual(self.store.state['memory'],[])
        self.assertEqual(p['candidate']['preference_id'],'P04')
        self.call('reject_memory',proposal_id=p['proposal_id'])
        self.assertEqual(self.store.state['memory'],[])
        self.assertEqual(digest(self.store.state['approved']),approved_before)
        saved=self.save_weekends()
        self.assertEqual(saved['preference_id'],'P04')
        self.assertEqual(saved['memory_status'],'approved')
        self.assertEqual(digest(self.store.state['approved']),approved_before)
        with self.assertRaises(Problem):self.call('approve_memory',proposal_id=p['proposal_id'])

    def test_memory_preview_exposes_schedule_movement_and_soft_cost_before_approval(self):
        approved_before=digest(self.store.state['approved'])
        self.call('propose_memory',candidate=WEEKENDS,request_text='Remember AI101 weekends for future plans.')
        proposal=self.store.state['memory_proposal']
        impact=proposal['impact']
        self.assertTrue(impact['hard_checks_passed'])
        self.assertGreater(impact['preferred_hours_after'],impact['preferred_hours_before'])
        self.assertTrue(any(t['course_id']=='AI101' and t['before']!=t['after'] for t in impact['changed_tasks']))
        warnings={w['category']:w for w in impact['warning_comparison']}
        self.assertEqual((warnings['completion_buffer']['before'],warnings['completion_buffer']['after']),(0,1))
        self.assertEqual((warnings['daytime']['before'],warnings['daytime']['after']),(12,13))
        self.assertEqual(self.store.state['memory'],[])
        self.assertEqual(digest(self.store.state['approved']),approved_before)

    def test_data_change_clears_an_outdated_memory_comparison(self):
        self.call('propose_memory',candidate=WEEKENDS,request_text='Remember AI101 weekends for future plans.')
        old=self.store.state['memory_proposal']['proposal_id']
        inputs=deepcopy(self.store.state['inputs'])
        inputs['tasks'][0]['title']='Updated prototype title'
        self.call('inputs',inputs=inputs)
        self.assertIsNone(self.store.state['memory_proposal'])
        with self.assertRaises(Problem):self.call('approve_memory',proposal_id=old)

    def test_restart_retrieves_memory_and_future_draft_uses_it(self):
        self.save_weekends()
        restarted=Store(self.tmp.name)
        self.assertEqual(restarted.state['memory'][0]['preference_id'],'P04')
        suggestion=recommend_course(restarted.state['inputs'],restarted.state['memory'],'AI101')
        self.assertEqual(suggestion['saved_preferences_used'][0]['preference_id'],'P04')
        self.assertTrue(suggestion['hard_checks_passed'])
        restarted.mutate('generate',{'state_version':restarted.state['state_version']})
        draft=restarted.state['draft']
        self.assertIn('P04',draft['used_memory_ids'])
        self.assertTrue(validate_plan(draft,restarted.state['inputs'])['valid'])
        self.assertTrue(any('P04 favors this day' in s['reason'] for s in draft['sessions']))

    def test_edit_is_previewed_then_saved_and_survives_restart(self):
        original=self.save_weekends()
        message='Replace my saved AI101 weekend preference with a preference for weekdays. Show the replacement before saving.'
        intent=self.intent(message)
        self.assertEqual(intent['candidate'],WEEKDAYS)
        self.call('propose_memory',candidate=intent['candidate'],preference_id='P04',request_text=message)
        p=self.store.state['memory_proposal']
        self.assertEqual(p['before'],original)
        self.assertEqual(self.store.state['memory'][0],original)
        self.call('approve_memory',proposal_id=p['proposal_id'])
        restarted=Store(self.tmp.name)
        self.assertEqual(restarted.state['memory'][0]['preferred_days'],WEEKDAYS['preferred_days'])
        self.assertEqual(restarted.state['memory'][0]['preference_id'],'P04')
        suggestion=recommend_course(restarted.state['inputs'],restarted.state['memory'],'AI101')
        self.assertIn('weekdays',suggestion['saved_preferences_used'][0]['description'])

    def test_delete_removes_future_use_after_restart_without_touching_approved_plan(self):
        self.save_weekends()
        before=digest(self.store.state['approved'])
        result=self.intent('Delete my saved AI101 day preference P04.')
        self.assertEqual(result['status'],'delete_memory')
        self.call('delete_memory',preference_id=result['preference_id'])
        restarted=Store(self.tmp.name)
        self.assertEqual(restarted.state['memory'],[])
        self.assertEqual(digest(restarted.state['approved']),before)
        suggestion=recommend_course(restarted.state['inputs'],restarted.state['memory'],'AI101')
        self.assertEqual(suggestion['saved_preferences_used'],[])
        restarted.mutate('generate',{'state_version':restarted.state['state_version']})
        self.assertEqual(restarted.state['draft']['used_memory_ids'],[])


class Phase3HTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.server=Server(0,Path(self.tmp.name))
        self.worker=threading.Thread(target=self.server.serve_forever,daemon=True);self.worker.start()

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.worker.join();self.tmp.cleanup()

    def request(self,path,body=None):
        headers={'Content-Type':'application/json','X-Planner-Token':self.server.token}
        req=urllib.request.Request(self.server.origin+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
        with urllib.request.urlopen(req,timeout=10) as response:return json.load(response)

    def test_http_clarification_memory_approval_and_retrieval(self):
        state=self.request('/api/state')
        result=self.request('/api/interpret_intent',{'state_version':state['state_version'],'message':'I need a plan for a new AI101 assignment soon.'})
        self.assertEqual({q['field'] for q in result['intent']['questions']},{'deadline','estimated_hours'})
        self.assertEqual(result['state']['state_version'],state['state_version'])
        message='For future plans, remember that I prefer AI101 study on weekends when feasible.'
        result=self.request('/api/interpret_intent',{'state_version':state['state_version'],'message':message})
        self.assertEqual(result['intent']['status'],'memory_proposal')
        self.assertEqual(result['state']['memory'],[])
        proposal=result['state']['memory_proposal']
        state=self.request('/api/approve_memory',{'state_version':result['state']['state_version'],'proposal_id':proposal['proposal_id']})
        self.assertEqual(state['memory'][0]['preference_id'],'P04')
        result=self.request('/api/interpret_intent',{'state_version':state['state_version'],'message':'Suggest when to study AI101 and explain which saved preferences you used.'})
        self.assertEqual(result['recommendation']['saved_preferences_used'][0]['preference_id'],'P04')


if __name__=='__main__':unittest.main()
