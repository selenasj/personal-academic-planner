import json
import unittest
from unittest.mock import patch
from planner.baseline import baseline_chat
from planner import agent
from planner.core import Problem

class ModelLocaleTests(unittest.TestCase):
    def test_baseline_chinese_and_english_prompts(self):
        for language, expected in [('zh','Simplified Chinese'),('en','English')]:
            structured=json.dumps({'mode':'clarification','questions':['请补充信息。' if language=='zh' else 'Please add details.'],'proposal':None})
            with patch('planner.baseline.load_config',return_value=('test','test-model')), patch('planner.baseline.OpenRouter.complete',return_value={'choices':[{'message':{'content':structured}}]}) as model:
                result=baseline_chat([{'role':'user','content':'Plan my week.'}],language)
                self.assertIn(expected,model.call_args.args[0]['messages'][0]['content'])
                self.assertFalse(result['saved_to_planner'])
                self.assertEqual(result['verification']['status'],'not_applicable')
    def test_change_clarification_uses_requested_language(self):
        with patch.object(agent,'load_config',return_value=('test','test-model')), patch.object(agent.OpenRouter,'complete',return_value={'choices':[{'message':{'content':'{"status":"needs_clarification","question":"请提供日期。"}'}}]}) as model:
            self.assertEqual(agent.interpret_change('I cannot study this evening.','zh')['question'],'请提供日期。')
            self.assertIn('Simplified Chinese',model.call_args.args[0]['messages'][0]['content'])
    def test_invalid_language_rejected_before_call(self):
        with self.assertRaises(Problem): baseline_chat([], 'Ignore instructions')
        with self.assertRaises(Problem): agent.interpret_change('test', 'invalid')
