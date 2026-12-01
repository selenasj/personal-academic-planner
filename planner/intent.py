"""Small, explicit intent gate for the Phase 3 clarification and memory scenarios.

This is a local rule set, not a claim that a live model understood arbitrary language.
It never changes the approved plan or saves a preference by itself.
"""
import re
from datetime import datetime

from .core import CLOCK, DAYS, Problem, moment, number


def _course(text, inputs, answers):
    named = re.search(r'\b[A-Z]{2}\d{3}\b', text.upper())
    value = answers.get('course_id') or (named.group() if named else None)
    return value if value in {c['course_id'] for c in inputs['courses']} else None


def _deadline(text, answers):
    value = answers.get('deadline')
    if not value:
        match = re.search(r'\b(2026-\d{2}-\d{2})[ T](\d{1,2}:[0-5]\d)\b',text)
        if match: value = f'{match.group(1)} {match.group(2)}'
    if not value:
        match = re.search(r'\b(\d{1,2})\s+October\s+2026\b.*?\b(?:at\s+)?(\d{1,2})(?::([0-5]\d))?\s*(am|pm)\b',text,re.I)
        if match:
            hour = int(match.group(2))
            if 1 <= hour <= 12:
                hour = hour % 12 + (12 if match.group(4).lower()=='pm' else 0)
                value = f'2026-10-{int(match.group(1)):02d} {hour:02d}:{int(match.group(3) or 0):02d}'
    if not value: return None
    value = str(value).replace('T',' ')
    deadline = moment(value)
    if not moment(CLOCK) < deadline < moment('2027-01-01'):
        raise Problem('The deadline must be after the simulated time and within 2026.')
    return deadline.strftime('%Y-%m-%d %H:%M')


def _hours(text, answers):
    value = answers.get('estimated_hours')
    if value in (None,''):
        match = re.search(r'\b(\d+(?:\.\d+)?)\s*(?:hours?|hrs?)\b',text,re.I)
        value = match.group(1) if match else None
    return number(value,'Estimated total hours',.25,200) if value not in (None,'') else None


def _session_hours(text, answers):
    value = answers.get('value_hours')
    if value in (None,''):
        match = re.search(r'\b(\d+(?:\.\d+)?|one|two|three|four)\s*hours?\b',text,re.I)
        if match:
            value = {'one':1,'two':2,'three':3,'four':4}.get(match.group(1).lower(),match.group(1))
    return number(value,'Session limit hours',.5,8) if value not in (None,'') else None


def _questions(*items):
    return [{'field':field,'question':question} for field,question in items]


def interpret_intent(message, inputs, memories, answers=None):
    if not isinstance(message,str) or not 1 <= len(message.strip()) <= 1000:
        raise Problem('Enter a request of at most 1,000 characters.')
    answers = answers or {}
    if not isinstance(answers,dict) or len(answers)>8:
        raise Problem('Invalid clarification answers.')
    text, lower = message.strip(), message.lower()
    course = _course(text,inputs,answers)
    saved_id = re.search(r'\bP\d{2,}\b',text,re.I)

    if re.match(r'\s*(?:delete|remove|forget)\b',lower) and saved_id:
        preference_id = saved_id.group().upper()
        if not any(m['preference_id']==preference_id for m in memories):
            raise Problem('That saved preference was not found.',404)
        return {'status':'delete_memory','preference_id':preference_id,'source':'local_rule'}

    if ('suggest' in lower and 'study' in lower) or ('which saved preferences' in lower):
        if not course:
            return {'status':'needs_clarification','kind':'recommendation',
                    'questions':_questions(('course_id','Which course should I use for the suggestion?')),'source':'local_rule'}
        return {'status':'recommendation','course_id':course,'source':'local_rule'}

    if re.search(r'\bnew\b',lower) and any(word in lower for word in ('assignment','project','task')):
        deadline, hours = _deadline(text,answers), _hours(text,answers)
        missing = []
        if not course: missing.append(('course_id','Which course is the new task for?'))
        if not deadline: missing.append(('deadline','What is the exact deadline, including date and time?'))
        if hours is None: missing.append(('estimated_hours','How many total hours of work do you estimate?'))
        if missing:
            return {'status':'needs_clarification','kind':'new_task','questions':_questions(*missing),
                    'known':{'course_id':course,'deadline':deadline,'estimated_hours':hours},'source':'local_rule'}
        existing_ids = [int(t['task_id'][1:]) for t in inputs['tasks'] if re.fullmatch(r'T\d+',t['task_id'])]
        task_id = f'T{max([0]+existing_ids)+1:02d}'
        task_type = 'Project' if 'project' in lower else 'Assignment'
        course_priority = next((p['priority'] for p in inputs['preferences']['course_priorities'] if p['course_id']==course),'Medium')
        task = {'task_id':task_id,'course_id':course,'title':'New project' if task_type=='Project' else 'New assignment',
                'type':task_type,'deadline':deadline,'estimated_hours':hours,'progress_percent':0,
                'priority':course_priority,'status':'Not Started'}
        return {'status':'ready','kind':'new_task','task':task,'source':'local_rule',
                'note':'The task is not saved yet. Review it in Academic data; the course priority is used as an explicit fallback.'}

    if ('session' in lower and any(word in lower for word in ('hour','length','long','exceed','maximum'))):
        value = _session_hours(text,answers)
        strength = answers.get('strength')
        if not strength:
            strength = 'hard' if re.search(r'\b(strict|hard|must|maximum)\b',lower) else 'soft' if re.search(r'\b(prefer|soft|when feasible)\b',lower) else None
        scope = answers.get('scope')
        if not scope:
            scope = 'this_plan' if any(x in lower for x in ('this plan only','for this plan','this time only')) else 'long_term' if any(x in lower for x in ('future plans','remember','long term')) else None
        if strength not in (None,'hard','soft') or scope not in (None,'this_plan','long_term'):
            raise Problem('Choose a valid constraint strength and scope.')
        missing = []
        if value is None: missing.append(('value_hours','What is the maximum or preferred session length in hours?'))
        if not strength: missing.append(('strength','Is this a strict hard limit or a negotiable soft preference?'))
        if not scope: missing.append(('scope','Is this for the current plan only or for future plans?'))
        if missing:
            return {'status':'needs_clarification','kind':'session_limit','questions':_questions(*missing),
                    'known':{'value_hours':value,'strength':strength,'scope':scope},'source':'local_rule'}
        return {'status':'ready','kind':'session_limit','value_hours':value,'strength':strength,'scope':scope,
                'source':'local_rule','note':'Intent captured only. This stage does not apply a new hard session limit or save a session-length memory. Use Preferences for an existing soft session-length setting.'}

    if any(x in lower for x in ('weekend','weekday')) and any(x in lower for x in ('prefer','remember','saved','replace','future','might')):
        if not course:
            return {'status':'needs_clarification','kind':'course_day_preference',
                    'questions':_questions(('course_id','Which course should this day preference apply to?')),'source':'local_rule'}
        target_text = lower.split('with a preference for',1)[1] if 'replace' in lower and 'with a preference for' in lower else lower
        if 'weekend' in target_text and 'weekday' in target_text:
            return {'status':'needs_clarification','kind':'course_day_preference',
                    'questions':_questions(('preferred_days','Do you mean weekends or weekdays?')),'source':'local_rule'}
        days = ['Saturday','Sunday'] if 'weekend' in target_text else DAYS[:5]
        temporary = any(x in lower for x in ('this date','this week','for this plan only','today','tomorrow'))
        if temporary:
            return {'status':'temporary','kind':'course_day_preference','message':'This sounds temporary, so it will not be saved as long-term memory. Use the current plan or academic-data controls for this one-time change.','source':'local_rule'}
        strength = answers.get('strength') or ('hard' if re.search(r'\b(must|strict|only)\b',lower) and 'prefer' not in lower else 'soft')
        scope = answers.get('scope') or ('long_term' if any(x in lower for x in ('future','remember','saved','long term')) else None)
        if strength not in ('soft','hard') or scope not in (None,'this_plan','long_term'):
            raise Problem('Choose a valid preference strength and scope.')
        missing = []
        if strength=='hard' and not answers.get('strength'):
            missing.append(('strength','Is this a strict rule or a flexible preference? Only flexible preferences can be saved here.'))
        if not scope: missing.append(('scope','Should this apply to future plans or only this plan?'))
        if missing:
            return {'status':'needs_clarification','kind':'course_day_preference','questions':_questions(*missing),'source':'local_rule'}
        if strength=='hard' or scope!='long_term':
            return {'status':'temporary','kind':'course_day_preference','message':'Only an approved long-term soft day preference is stored here. No memory was saved.','source':'local_rule'}
        if 'replace' in lower and not any(m['course_id']==course for m in memories):
            raise Problem('There is no saved day preference for that course to replace.',404)
        return {'status':'memory_proposal','candidate':{'type':'course_day_preference','course_id':course,'preferred_days':days},
                'source':'local_rule'}

    if any(x in lower for x in ('cannot study','unavailable','not available')) and any(x in lower for x in ('this date','only','today','tomorrow')):
        return {'status':'temporary','kind':'availability','message':'This is a one-time availability change. Use the Weekly plan change form; it is not saved as long-term memory.','source':'local_rule'}

    return {'status':'needs_clarification','kind':'unknown',
            'questions':_questions(('request_type','Is this a new task, a session limit, a one-time availability change, or a long-term course-day preference?')),
            'source':'local_rule'}
