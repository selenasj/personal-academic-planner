import csv
import io
import json
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from planner.core import load_dataset, free_intervals, generate_plan, validate_plan, remaining, digest, Store, Problem
from planner import agent
from server import Server


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=Store(self.tmp.name)
        self.inputs,self.baseline=load_dataset()

    def tearDown(self): self.tmp.cleanup()

    def call(self,action,**values):
        return self.store.mutate(action,{'state_version':self.store.state['state_version'],**values})

    def make_draft(self):
        self.call('generate');return deepcopy(self.store.state['draft'])

    def binding(self,draft):return {'plan_id':draft['plan_id'],'proposal_revision':draft['proposal_revision']}

    def test_workload_rounds_up_once_per_task(self):
        t=next(t for t in self.inputs['tasks'] if t['task_id']=='T03')
        self.assertEqual(remaining(t),6)
        t['progress_percent']=100
        self.assertEqual(remaining(t),0)

    def test_baseline_hard_valid_but_soft_exceptions_visible(self):
        result=validate_plan(self.baseline,self.inputs)
        self.assertTrue(result['valid']);self.assertEqual(result['total_hours'],33)
        self.assertTrue(any('continuous 3-hour' in w for w in result['warnings']))
        self.assertTrue(any('early-completion buffer' in w for w in result['warnings']))

    def test_generated_plan_covers_all_work_and_all_constraints(self):
        result=validate_plan(generate_plan(self.inputs),self.inputs)
        self.assertTrue(result['valid'],result['errors'])
        self.assertEqual(result['total_hours'],33)
        self.assertTrue(all(x<=15 for x in result['weekly_hours'].values()))

    def test_deadline_equality_is_allowed(self):
        p=deepcopy(self.baseline)
        self.inputs['tasks'][3]['deadline']='2026-10-24 17:00'
        result=validate_plan(p,self.inputs)
        deadline_errors=[x for x in result['errors'] if 'Ends after the deadline' in x]
        self.assertEqual(len(deadline_errors),1)
        self.assertIn('PS14',deadline_errors[0])

    def test_no_available_time_before_deadline_is_infeasible(self):
        self.inputs['tasks'][2]['deadline']='2026-10-15 08:00'
        with self.assertRaisesRegex(Problem,'No feasible plan'):generate_plan(self.inputs)

    def test_duplicate_availability_does_not_create_capacity(self):
        self.inputs['availability']*=2
        self.assertTrue(validate_plan(generate_plan(self.inputs),self.inputs)['valid'])

    def test_no_window_masks_overlap_even_when_yes_row_remains(self):
        yes={'date':'2026-10-21','start_time':'19:00','end_time':'22:00','available':'Yes','temporary':'No'}
        no={**yes,'start_time':'20:00','end_time':'21:00','available':'No','temporary':'Yes'}
        self.inputs['availability']=[yes,no]
        self.assertEqual([(a.strftime('%H:%M'),b.strftime('%H:%M')) for a,b in free_intervals(self.inputs)],
                         [('19:00','20:00'),('21:00','22:00')])

    def test_wednesday_no_window_invalidates_old_plan_and_blocks_regeneration(self):
        self.make_draft()
        approved=digest(self.store.state['approved'])
        inputs=deepcopy(self.store.state['inputs'])
        inputs['availability'].append({'date':'2026-10-21','start_time':'19:00','end_time':'22:00',
                                       'available':'No','temporary':'Yes'})
        self.call('inputs',inputs=inputs)
        self.assertIsNone(self.store.state['draft'])
        self.assertEqual(digest(self.store.state['approved']),approved)
        self.assertFalse(self.store.view()['approved_check']['valid'])
        self.call('generate')
        draft=self.store.state['draft']
        self.assertTrue(validate_plan(draft,inputs)['valid'])
        self.assertFalse(any(s['date']=='2026-10-21' and s['start_time']<'22:00' and s['end_time']>'19:00'
                             for s in draft['sessions']))

    def test_preference_warnings_are_grouped_without_hiding_details(self):
        result=validate_plan(generate_plan(self.inputs),self.inputs)
        self.assertEqual(sum(group['count'] for group in result['warning_groups']),len(result['warnings']))
        self.assertTrue(all(group['count']==len(group['items']) for group in result['warning_groups']))
        self.assertEqual({g['category'] for g in result['warning_groups']},
                         {'daytime','session_length'})
        baseline_groups=validate_plan(self.baseline,self.inputs)['warning_groups']
        self.assertIn('completion_buffer',{g['category'] for g in baseline_groups})

    def test_reject_preserves_approved_and_preferences(self):
        before=digest(self.store.state['approved']);prefs=digest(self.store.state['inputs']['preferences'])
        draft=self.make_draft();self.call('reject',**self.binding(draft))
        self.assertEqual(digest(self.store.state['approved']),before)
        self.assertEqual(digest(self.store.state['inputs']['preferences']),prefs)
        self.assertIsNone(self.store.state['draft'])

    def test_approval_commits_exact_draft_and_survives_restart(self):
        draft=self.make_draft();before=digest(self.store.state['inputs']['preferences'])
        self.call('approve',**self.binding(draft))
        self.assertEqual(self.store.state['approved']['sessions'],draft['sessions'])
        self.assertEqual(self.store.state['approved']['revision'],2)
        self.assertEqual(digest(self.store.state['inputs']['preferences']),before)
        self.assertEqual(Store(self.tmp.name).state,self.store.state)

    def test_manual_invalid_edit_is_saved_as_draft_but_cannot_be_approved(self):
        draft=self.make_draft();approved=digest(self.store.state['approved']);ss=draft['sessions'][0]
        self.call('edit',**self.binding(draft),session={**ss,'start_time':'02:00','end_time':'04:00'})
        current=self.store.state['draft']
        self.assertFalse(validate_plan(current,self.store.state['inputs'])['valid'])
        with self.assertRaises(Problem):self.call('approve',**self.binding(current))
        self.assertEqual(digest(self.store.state['approved']),approved)

    def test_stale_proposal_approval_is_rejected(self):
        draft=self.make_draft();ss=draft['sessions'][0]
        self.call('edit',**self.binding(draft),session=ss)
        with self.assertRaises(Problem):self.call('approve',**self.binding(draft))

    def test_stale_tab_is_rejected(self):
        with self.assertRaises(Problem):self.store.mutate('generate',{'state_version':0})

    def test_changed_inputs_invalidate_draft_without_mutating_approved(self):
        self.make_draft();before=digest(self.store.state['approved'])
        new=deepcopy(self.store.state['inputs']);new['tasks'][0]['title']='Changed title'
        self.call('inputs',inputs=new)
        self.assertIsNone(self.store.state['draft'])
        self.assertEqual(digest(self.store.state['approved']),before)
        self.assertTrue(self.store.view()['approved_stale'])

    def test_invalid_csv_is_atomic(self):
        before=digest(self.store.state)
        with self.assertRaises(Problem):self.call('import',kind='tasks',content='task_id,bad\nT01,x')
        self.assertEqual(digest(self.store.state),before)

    def test_csv_import_creates_new_input_revision(self):
        rows=deepcopy(self.inputs['tasks']);rows[0]['title']='Imported title'
        stream=io.StringIO();w=csv.DictWriter(stream,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
        self.call('import',kind='tasks',content=stream.getvalue())
        self.assertEqual(self.store.state['inputs']['tasks'][0]['title'],'Imported title')
        self.assertEqual(self.store.state['input_revision'],2)

    def test_disk_failure_rolls_back_in_memory_state(self):
        before=digest(self.store.state)
        with patch.object(self.store,'save',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):self.call('generate')
        self.assertEqual(digest(self.store.state),before)

    def test_s01_change_proposal_is_minimal_and_not_committed_before_approval(self):
        message='I cannot study on Wednesday, 21 October 2026, from 7 pm to 10 pm. This is only for that date.'
        with patch.object(agent,'load_config',side_effect=agent.RunError('Missing key')):
            interpreted=agent.interpret_change(message)
        self.assertEqual(interpreted['source'],'local_rule')
        original_plan=digest(self.store.state['approved']);original_inputs=digest(self.store.state['inputs'])
        self.call('propose_change',request_text=message,change=interpreted['change'],source=interpreted['source'])
        p=self.store.state['change_proposal'];c=p['comparison']
        self.assertEqual(digest(self.store.state['approved']),original_plan)
        self.assertEqual(digest(self.store.state['inputs']),original_inputs)
        self.assertEqual({m['session_id'] for m in c['moved']},{'PS07','PS08'})
        self.assertEqual(c['unchanged_count'],15)
        self.assertEqual(c['moved_hours'],3)
        self.assertEqual(c['before_weekly_hours'],c['after_weekly_hours'])
        self.assertTrue(self.store.view()['change_check']['valid'])
        self.assertFalse(any(s['date']=='2026-10-21' and s['start_time']<'22:00' and s['end_time']>'19:00' for s in p['plan']['sessions']))

    def test_s01_offers_three_distinct_valid_tradeoff_strategies(self):
        change={'kind':'unavailable','date':'2026-10-21','start_time':'19:00','end_time':'22:00','temporary':True}
        before=digest((self.store.state['approved'],self.store.state['inputs']))
        self.call('propose_change',request_text='S01',change=change,source='local_rule')
        proposal=self.store.state['change_proposal'];options=proposal['options']
        self.assertEqual([o['strategy_id'] for o in options],['minimal','evening','deadline'])
        signatures=[]
        for option in options:
            self.assertTrue(validate_plan(option['plan'],proposal['proposed_inputs'])['valid'])
            self.assertTrue(option['hard_checks']['passed'])
            self.assertTrue(option['helps'] and option['costs'] and option['still_unknown'])
            signatures.append(tuple((m['session_id'],m['after']['date'],m['after']['start_time'])
                                    for m in option['comparison']['moved']))
        self.assertEqual(len(set(signatures)),3)
        self.assertEqual(digest((self.store.state['approved'],self.store.state['inputs'])),before)

    def test_selecting_repair_strategy_changes_only_pending_proposal(self):
        change={'kind':'unavailable','date':'2026-10-21','start_time':'19:00','end_time':'22:00','temporary':True}
        before=digest((self.store.state['approved'],self.store.state['inputs']))
        self.call('propose_change',request_text='S01',change=change,source='local_rule')
        evening=deepcopy(next(o for o in self.store.state['change_proposal']['options'] if o['strategy_id']=='evening'))
        self.call('select_change_option',strategy_id='evening')
        proposal=self.store.state['change_proposal']
        self.assertEqual(proposal['selected_strategy'],'evening')
        self.assertEqual(proposal['plan']['sessions'],evening['plan']['sessions'])
        self.assertEqual(digest((self.store.state['approved'],self.store.state['inputs'])),before)
        self.call('approve_change',plan_id=proposal['plan']['plan_id'],proposal_revision=1)
        self.assertEqual(self.store.state['approved']['sessions'],evening['plan']['sessions'])

    def test_requesting_change_preserves_existing_draft_until_decision(self):
        draft=self.make_draft()
        change={'kind':'unavailable','date':'2026-10-21','start_time':'19:00','end_time':'22:00','temporary':True}
        self.call('propose_change',request_text='S01',change=change,source='local_rule')
        self.assertEqual(self.store.state['draft'],draft)
        p=self.store.state['change_proposal']
        self.call('reject_change',plan_id=p['plan']['plan_id'],proposal_revision=1)
        self.assertEqual(self.store.state['draft'],draft)

    def test_s01_approval_commits_window_and_plan_together_and_survives_restart(self):
        change={'kind':'unavailable','date':'2026-10-21','start_time':'19:00','end_time':'22:00','temporary':True}
        self.call('propose_change',request_text='S01',change=change,source='local_rule')
        p=deepcopy(self.store.state['change_proposal'])
        self.call('approve_change',plan_id=p['plan']['plan_id'],proposal_revision=p['plan']['proposal_revision'])
        self.assertIsNone(self.store.state['change_proposal'])
        self.assertEqual(self.store.state['approved']['sessions'],p['plan']['sessions'])
        self.assertEqual(self.store.state['approved']['revision'],2)
        self.assertEqual(self.store.state['input_revision'],2)
        self.assertEqual(self.store.state['approved_input_revision'],2)
        self.assertIn({'date':'2026-10-21','start_time':'19:00','end_time':'22:00','available':'No','temporary':'Yes'},self.store.state['inputs']['availability'])
        self.assertTrue(self.store.view()['approved_check']['valid'])
        self.assertEqual(Store(self.tmp.name).state,self.store.state)
        with self.assertRaises(Problem):self.call('approve_change',plan_id=p['plan']['plan_id'],proposal_revision=1)

    def test_reject_and_stale_change_never_update_approved_data(self):
        change={'kind':'unavailable','date':'2026-10-21','start_time':'19:00','end_time':'22:00','temporary':True}
        before=digest((self.store.state['approved'],self.store.state['inputs']))
        self.call('propose_change',request_text='S01',change=change,source='local_rule')
        p=deepcopy(self.store.state['change_proposal'])
        with self.assertRaises(Problem):self.store.mutate('approve_change',{'state_version':1,'plan_id':p['plan']['plan_id'],'proposal_revision':1})
        self.call('reject_change',plan_id=p['plan']['plan_id'],proposal_revision=1)
        self.assertEqual(digest((self.store.state['approved'],self.store.state['inputs'])),before)
        self.assertIsNone(self.store.state['change_proposal'])

    def test_ambiguous_change_requests_clarification_and_recurring_is_not_assumed(self):
        with patch.object(agent,'load_config',side_effect=agent.RunError('Missing key')):
            for message in ['I cannot study Wednesday evening','I cannot study every Wednesday, 21 October 2026, from 7 pm to 10 pm']:
                self.assertEqual(agent.interpret_change(message)['status'],'needs_clarification')
            self.assertEqual(agent.interpret_change('I am unavailable on 2026-10-21 from 19:00 to 22:00')['change']['end_time'],'22:00')

    def test_negated_recurring_word_keeps_one_date_change_temporary(self):
        message='I cannot study on Friday, 23 October 2026, from 7 pm to 10 pm. This is only for that date; do not remember it as a recurring preference.'
        with patch.object(agent,'load_config',side_effect=agent.RunError('Missing key')):
            interpreted=agent.interpret_change(message)
        self.assertEqual(interpreted['status'],'ready')
        self.assertEqual(interpreted['change']['date'],'2026-10-23')
        self.assertEqual((interpreted['change']['start_time'],interpreted['change']['end_time']),('19:00','22:00'))
        self.assertTrue(interpreted['change']['temporary'])
        before=digest(self.store.state['memory'])
        self.call('propose_change',request_text=message,change=interpreted['change'],source='local_rule')
        self.assertEqual(digest(self.store.state['memory']),before)
        self.assertEqual([row['session_id'] for row in self.store.state['change_proposal']['comparison']['moved']],['PS10'])

    def test_live_model_fields_are_checked_before_a_proposal(self):
        message='I cannot study on Wednesday, 21 October 2026, from 7 pm to 10 pm. This is only for that date.'
        payload={'status':'ready','change':{'kind':'unavailable','date':'2026-10-21','start_time':'19:00','end_time':'22:00','temporary':True}}
        with patch.object(agent,'load_config',return_value=('test-key','test-model')):
            with patch.object(agent.OpenRouter,'complete',return_value={'choices':[{'message':{'content':json.dumps(payload)}}]}):
                result=agent.interpret_change(message)
                self.assertEqual(result['source'],'live_model')
            fenced='```json\n'+json.dumps(payload)+'\n```'
            with patch.object(agent.OpenRouter,'complete',return_value={'choices':[{'message':{'content':fenced}}]}):
                self.assertEqual(agent.interpret_change(message)['status'],'ready')
            payload['change']['date']='2026-10-28'
            with patch.object(agent.OpenRouter,'complete',return_value={'choices':[{'message':{'content':json.dumps(payload)}}]}):
                self.assertEqual(agent.interpret_change(message)['status'],'needs_clarification')

    def test_live_model_time_must_match_the_students_explicit_hours(self):
        message='I cannot study on Wednesday, 21 October 2026, from 7 pm to 10 pm. This is only for that date.'
        wrong={'status':'ready','change':{'kind':'unavailable','date':'2026-10-21','start_time':'09:00','end_time':'10:00','temporary':True}}
        with patch.object(agent,'load_config',return_value=('test-key','test-model')):
            with patch.object(agent.OpenRouter,'complete',return_value={'choices':[{'message':{'content':json.dumps(wrong)}}]}):
                result=agent.interpret_change(message)
        self.assertEqual(result['status'],'needs_clarification')
        self.assertIn('19:00–22:00',result['question'])
        self.assertIn('09:00–10:00',result['question'])
        self.assertIsNone(self.store.state['change_proposal'])

    def test_failed_repair_does_not_leave_a_pending_or_mutate_approved_data(self):
        next(t for t in self.store.state['inputs']['tasks'] if t['task_id']=='T08')['deadline']='2026-10-15 11:00'
        before=digest(self.store.state)
        change={'kind':'unavailable','date':'2026-10-15','start_time':'00:00','end_time':'23:45','temporary':True}
        with self.assertRaises(Problem):self.call('propose_change',request_text='S01',change=change,source='local_rule')
        self.assertEqual(digest(self.store.state),before)


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.server=Server(0,Path(self.tmp.name))
        self.worker=threading.Thread(target=self.server.serve_forever,daemon=True);self.worker.start()

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.worker.join();self.tmp.cleanup()

    def request(self,path,body=None,token=True,origin=None):
        headers={'Content-Type':'application/json'}
        if token:headers['X-Planner-Token']=self.server.token
        if origin:headers['Origin']=origin
        req=urllib.request.Request(self.server.origin+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
        return urllib.request.urlopen(req,timeout=10)

    def test_server_blocks_missing_token_and_cross_origin(self):
        for kwargs in [{'token':False},{'origin':'https://unrelated.example'}]:
            with self.assertRaises(urllib.error.HTTPError) as exc:self.request('/api/state',**kwargs)
            self.assertEqual(exc.exception.code,403)

    def test_assets_and_http_generate_approve(self):
        with self.request('/') as r:self.assertIn('Academic Planner',r.read().decode())
        with self.request('/api/state') as r:s=json.load(r)
        with self.request('/api/generate',{'state_version':s['state_version']}) as r:s=json.load(r)
        self.assertIsNotNone(s['draft']);self.assertTrue(s['draft_check']['valid'])
        draft=s['draft']
        with self.request('/api/approve',{'state_version':s['state_version'],'plan_id':draft['plan_id'],'proposal_revision':draft['proposal_revision']}) as r:result=json.load(r)
        self.assertEqual(result['approved']['sessions'],draft['sessions'])
        self.assertIsNone(result['draft'])

    def test_facilitator_recorder_is_separate_and_does_not_mutate_planner(self):
        with self.request('/study-recorder') as response:self.assertIn('Participant study recorder',response.read().decode())
        before=digest(self.server.store.state)
        record={'participant_id':'P01','condition':'interactive','task':'A','interface_language':'en',
                'completion':'met','control_rating':4,'assumption_rating':5,'corrections':1,
                'model_failures':0,'approval_boundary':'yes','memory_result':'na',
                'observer_notes':'Used fictional data.','consent_confirmed':True}
        with self.request('/api/study_records',record) as response:saved=json.load(response)
        self.assertEqual(saved['count'],1)
        with self.request('/api/study_records') as response:listed=json.load(response)
        self.assertEqual(listed['records'][0]['participant_id'],'P01')
        self.assertEqual(digest(self.server.store.state),before)

    def test_model_not_configured_never_fakes_explanation(self):
        from planner import agent
        with patch.object(agent,'load_config',side_effect=agent.RunError('Missing key')):
            self.assertFalse(agent.status()['configured'])
            with self.assertRaises(Problem):agent.explain({}, {})

    def test_http_s01_interpret_propose_and_approve_boundary(self):
        with patch.object(agent,'load_config',side_effect=agent.RunError('Missing key')):
            with self.request('/api/state') as r:s=json.load(r)
            with self.request('/api/request_change',{'state_version':s['state_version'],'message':'I cannot study Wednesday evening'}) as r:ambiguous=json.load(r)
            self.assertIn('clarification',ambiguous)
            self.assertIsNone(ambiguous['state']['change_proposal'])
            message='I cannot study on Wednesday, 21 October 2026, from 7 pm to 10 pm. This is only for that date.'
            with self.request('/api/request_change',{'state_version':s['state_version'],'message':message}) as r:result=json.load(r)
            self.assertEqual(result['interpretation']['source'],'local_rule')
            proposed=result['state'];self.assertIsNotNone(proposed['change_proposal'])
            self.assertEqual(len(proposed['inputs']['availability']),16)
            plan=proposed['change_proposal']['plan']
            with self.request('/api/approve_change',{'state_version':proposed['state_version'],'plan_id':plan['plan_id'],'proposal_revision':1}) as r:saved=json.load(r)
            self.assertEqual(len(saved['inputs']['availability']),17)
            self.assertIsNone(saved['change_proposal'])

    def test_http_wrong_model_time_stops_before_repair(self):
        message='I cannot study on Wednesday, 21 October 2026, from 7 pm to 10 pm. This is only for that date.'
        wrong={'status':'ready','change':{'kind':'unavailable','date':'2026-10-21','start_time':'09:00','end_time':'10:00','temporary':True}}
        with self.request('/api/state') as r:before=json.load(r)
        with patch.object(agent,'load_config',return_value=('test-key','test-model')):
            with patch.object(agent.OpenRouter,'complete',return_value={'choices':[{'message':{'content':json.dumps(wrong)}}]}):
                with self.request('/api/request_change',{'state_version':before['state_version'],'message':message}) as r:result=json.load(r)
        self.assertIn('clarification',result)
        self.assertIn('19:00–22:00',result['clarification']['question'])
        self.assertIsNone(result['state']['change_proposal'])
        self.assertEqual(result['state']['state_version'],before['state_version'])
        self.assertEqual(result['state']['approved'],before['approved'])
        self.assertEqual(result['state']['inputs'],before['inputs'])


if __name__=='__main__':unittest.main()
