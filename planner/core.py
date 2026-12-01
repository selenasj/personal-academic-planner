from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import time
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_CEILING, InvalidOperation
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
CLOCK = '2026-10-14T20:00:00+08:00'
PRIORITIES = {'High': 0, 'Medium': 1, 'Low': 2}
DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
KINDS = {'tasks': ['task_id', 'course_id', 'title', 'type', 'deadline', 'estimated_hours', 'progress_percent', 'priority', 'status'],
         'courses': ['course_id', 'course_name', 'class_day', 'start_time', 'end_time'],
         'availability': ['date', 'start_time', 'end_time', 'available', 'temporary']}


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def moment(day, clock=None):
    try:
        value = datetime.fromisoformat(day.replace(' ', 'T') + (('T' + clock) if clock else ''))
        return value.replace(tzinfo=datetime.fromisoformat(CLOCK).tzinfo) if value.tzinfo is None else value
    except (ValueError, TypeError):
        raise Problem('Invalid date or time format.') from None


def week_of(day):
    value = moment(day)
    return (value - timedelta(days=value.weekday())).date().isoformat()


def number(value, label, lower=0, upper=1000):
    try:
        if isinstance(value, bool):
            raise ValueError
        result = float(value)
        if not math.isfinite(result) or not lower <= result <= upper:
            raise ValueError
        return result
    except (ValueError, TypeError):
        raise Problem(f'{label} must be between {lower} and {upper}.') from None


def remaining(task):
    raw = Decimal(str(task['estimated_hours'])) * (1 - Decimal(str(task['progress_percent'])) / 100)
    return float((raw / Decimal('.25')).to_integral_value(rounding=ROUND_CEILING) * Decimal('.25'))


def validate_inputs(inputs):
    try:
        for kind, columns in KINDS.items():
            rows = inputs[kind]
            if not isinstance(rows, list) or not 1 <= len(rows) <= (60 if kind == 'availability' else 30):
                raise Problem('Keep 1–30 courses or tasks and 1–60 availability windows.')
            for row in rows:
                if not isinstance(row, dict) or set(row) != set(columns):
                    raise Problem(f'Invalid columns for {kind}.')
                if any(not isinstance(v, (str, int, float)) or len(str(v)) > 500 for v in row.values()):
                    raise Problem('A field is too long or has an invalid type.')
        for kind, key in [('tasks', 'task_id'), ('courses', 'course_id')]:
            ids = [r[key] for r in inputs[kind]]
            if any(not isinstance(i, str) or not i.strip() or len(i) > 50 for i in ids) or len(set(ids)) != len(ids):
                raise Problem('Course and task IDs must be nonempty and unique.')
        course_ids = {c['course_id'] for c in inputs['courses']}
        window_start = moment('2026-01-01')
        window_end = moment('2027-01-01')
        for row in inputs['availability']:
            start, end = moment(row['date'], row['start_time']), moment(row['date'], row['end_time'])
            if not window_start <= start < end <= window_end or row['available'] not in ['Yes', 'No'] or row['temporary'] not in ['Yes', 'No']:
                raise Problem('Availability must fall within January–December 2026, and end after it starts.')
            if start.minute % 15 or end.minute % 15 or start.second or end.second:
                raise Problem('Time windows must align to 15-minute increments.')
        for row in inputs['courses']:
            if not row['course_name'].strip() or row['class_day'] not in DAYS or moment('2026-10-15', row['start_time']) >= moment('2026-10-15', row['end_time']):
                raise Problem('Enter a course name, weekday, and valid class times.')
        for row in inputs['tasks']:
            if row['course_id'] not in course_ids or not row['title'].strip() or row['priority'] not in PRIORITIES:
                raise Problem('Check the task title, associated course, and priority.')
            moment(row['deadline'])
            number(row['estimated_hours'], 'Estimated total hours', .25, 200)
            number(row['progress_percent'], 'Progress percentage', 0, 100)
        prefs = inputs['preferences']
        number(prefs['weekly_study_hour_limit'], 'Weekly study limit', .5, 80)
        if not isinstance(prefs['goal'], dict) or not isinstance(prefs['goal']['description'], str) or len(prefs['goal']['description']) > 1000:
            raise Problem('Enter a study goal of at most 1,000 characters.')
        for p in prefs['preferences']:
            if p['type'] == 'session_length': number(p['value_hours'], 'Preferred session length', .5, 4)
            if p['type'] == 'completion_buffer': number(p['value_days'], 'Preferred buffer days', 0, 14)
    except (KeyError, AttributeError, TypeError, InvalidOperation):
        raise Problem('Input data is incomplete. Check the fields.') from None
    return inputs


def load_dataset():
    base = ROOT / 'dataset'
    inputs = {}
    for kind in KINDS:
        with (base / 'project_data' / f'{kind}.csv').open(newline='') as handle:
            inputs[kind] = list(csv.DictReader(handle))
    inputs['preferences'] = json.loads((base / 'project_data/preferences.json').read_text())
    validate_inputs(inputs)
    return inputs, json.loads((base / 'project_data/approved_plan.json').read_text())


def free_intervals(inputs):
    """Union Yes windows, then let No windows and fixed classes remove time."""
    intervals, blocked = [], []
    for a in inputs['availability']:
        interval = (moment(a['date'], a['start_time']), moment(a['date'], a['end_time']))
        if a['available'] == 'Yes': intervals.append(interval)
        else: blocked.append(interval)
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]: merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else: merged.append((start, end))
    result = []
    for start, end in merged:
        pieces = [(max(start, moment(CLOCK)), end)]
        # A dated No window wins even when a matching or broader Yes row remains.
        for bs, be in blocked:
            next_pieces = []
            for a, b in pieces:
                if b <= bs or a >= be: next_pieces.append((a, b)); continue
                if a < bs: next_pieces.append((a, bs))
                if be < b: next_pieces.append((be, b))
            pieces = next_pieces
        for c in inputs['courses']:
            if start.strftime('%A') != c['class_day']: continue
            cs, ce = moment(start.date().isoformat(), c['start_time']), moment(start.date().isoformat(), c['end_time'])
            next_pieces = []
            for a, b in pieces:
                if b <= cs or a >= ce: next_pieces.append((a, b)); continue
                if a < cs: next_pieces.append((a, cs))
                if ce < b: next_pieces.append((ce, b))
            pieces = next_pieces
        result.extend((a, b) for a, b in pieces if b > a)
    return result


def validate_plan(plan, inputs):
    """Authoritative check shared by generator, manual editor and approval."""
    errors, warnings = [], []
    warning_groups = {}
    def warn(category, label, message):
        warnings.append(message)
        warning_groups.setdefault(category, {'category':category, 'label':label, 'items':[]})['items'].append(message)
    tasks = {t['task_id']: t for t in inputs['tasks']}
    total = {tid: 0 for tid in tasks}
    weekly = {}
    intervals, ids = [], set()
    available = free_intervals(inputs)
    prefs = {p['type']: p for p in inputs['preferences']['preferences']}
    cap = float(inputs['preferences']['weekly_study_hour_limit'])
    sessions = plan.get('sessions', [])
    if not isinstance(sessions, list) or len(sessions) > 500:
        return {'valid': False, 'errors': ['The study session list is invalid or too long.'], 'warnings': [], 'warning_groups': [], 'weekly_hours': {}}
    for s in sessions:
        try:
            tid, sid = s['task_id'], s['session_id']
            if tid not in tasks: raise Problem('Unknown task')
            if sid in ids: raise Problem('Duplicate session ID')
            ids.add(sid)
            start, end = moment(s['date'], s['start_time']), moment(s['date'], s['end_time'])
            hours = (end - start).total_seconds() / 3600
            if hours < .5 or start.minute % 15 or end.minute % 15 or start.second or end.second:
                errors.append(f'{sid}: Sessions must last at least 30 minutes and align to 15-minute increments.')
            if hours != number(s['planned_hours'], 'Session hours', .25, 24): errors.append(f'{sid}: Recorded hours do not match the start and end times.')
            if not any(a <= start < end <= b for a, b in available): errors.append(f'{sid}: Outside available time, inside a No availability window, or overlapping a fixed class.')
            if end > moment(tasks[tid]['deadline']): errors.append(f'{sid}: Ends after the deadline for {tasks[tid]["title"]}.')
            total[tid] += hours
            wk = week_of(s['date']); weekly[wk] = weekly.get(wk, 0) + hours
            intervals.append((start, end, sid))
            if start.hour < 18 and 'time_of_day' in prefs: warn('daytime', 'Daytime study', f'{sid} is scheduled during the day rather than in the preferred evening.')
        except (KeyError, TypeError, Problem) as exc:
            errors.append(f'Invalid session data: {str(exc)}')
    intervals.sort()
    for i, (start, end, sid) in enumerate(intervals):
        for start2, end2, sid2 in intervals[i+1:]:
            if start2 >= end: break
            errors.append(f'{sid} overlaps {sid2}.')
    length = float(prefs.get('session_length', {}).get('value_hours', 2))
    blocks = []
    for start, end, sid in intervals:
        if blocks and start - blocks[-1][1] < timedelta(minutes=15):
            blocks[-1] = (blocks[-1][0], max(end, blocks[-1][1]), blocks[-1][2] + [sid])
        else: blocks.append((start, end, [sid]))
    for start, end, sids in blocks:
        hours = (end-start).total_seconds()/3600
        if hours > length: warn('session_length', 'Long study blocks', f'{", ".join(sids)} form a continuous {hours:g}-hour study block, above the preferred {length:g} hours.')
    for tid, task in tasks.items():
        if abs(total[tid] - remaining(task)) > .00001: errors.append(f'{tid}: Needs {remaining(task):g} hours; currently scheduled {total[tid]:g} hours.')
        if task['type'] == 'Project' and total[tid]:
            end_times = [moment(s['date'], s['end_time']) for s in sessions if s.get('task_id') == tid]
            target = moment(task['deadline']) - timedelta(days=float(prefs.get('completion_buffer', {}).get('value_days', 2)))
            if end_times and max(end_times) > target: warn('completion_buffer', 'Project completion buffer', f'{tid} does not preserve the preferred early-completion buffer.')
    for wk, hours in weekly.items():
        if hours > cap: errors.append(f'The week of {wk} has {hours:g} hours, above the {cap:g}-hour limit.')
    groups = [{**group, 'count':len(group['items'])} for group in warning_groups.values()]
    return {'valid': not errors, 'errors': errors, 'warnings': warnings, 'warning_groups': groups, 'weekly_hours': weekly, 'total_hours': sum(total.values())}


def validate_memory_candidate(candidate, inputs):
    if not isinstance(candidate, dict) or set(candidate) != {'type', 'course_id', 'preferred_days'}:
        raise Problem('A saved preference needs a course and preferred days.')
    if candidate['type'] != 'course_day_preference':
        raise Problem('This stage saves course-day preferences only.')
    if candidate['course_id'] not in {c['course_id'] for c in inputs['courses']}:
        raise Problem('Choose a course from the academic data.')
    days = candidate['preferred_days']
    if not isinstance(days, list) or not days or len(days) > 7 or any(day not in DAYS for day in days) or len(set(days)) != len(days):
        raise Problem('Choose one or more valid weekdays.')
    return {'type':'course_day_preference', 'course_id':candidate['course_id'], 'preferred_days':deepcopy(days)}


def memory_description(candidate):
    days = candidate['preferred_days']
    label = 'weekends' if days == ['Saturday','Sunday'] else 'weekdays' if days == DAYS[:5] else ', '.join(days)
    return f'Prefer {candidate["course_id"]} study on {label} when feasible'


def validate_saved_memories(memories, inputs):
    if not isinstance(memories, list) or len(memories) > 20:
        raise Problem('The saved preference list is invalid or too long.')
    ids, courses = set(), set()
    for entry in memories:
        if not isinstance(entry, dict) or set(entry) != {'preference_id','type','description','course_id','preferred_days','scope','memory_status'}:
            raise Problem('A saved preference has invalid fields.')
        validate_memory_candidate({k:entry[k] for k in ('type','course_id','preferred_days')}, inputs)
        if not isinstance(entry['preference_id'],str) or not entry['preference_id'].startswith('P') or not entry['preference_id'][1:].isdigit() or entry['preference_id'] in ids or entry['course_id'] in courses:
            raise Problem('Saved preference IDs and courses must be unique.')
        if entry['description'] != memory_description(entry) or entry['scope'] != 'long_term' or entry['memory_status'] != 'approved':
            raise Problem('A saved preference is not approved or has inconsistent text.')
        ids.add(entry['preference_id']); courses.add(entry['course_id'])
    return memories


def generate_plan(inputs, memories=None):
    """Bounded backtracking, EDF task order. A timeout is NOT proof of infeasibility."""
    validate_inputs(inputs)
    memories = validate_saved_memories(memories or [], inputs)
    preferred_by_course = {m['course_id']:m for m in memories if m['type']=='course_day_preference'}
    intervals = free_intervals(inputs)
    tasks = sorted(inputs['tasks'], key=lambda t: (moment(t['deadline']), PRIORITIES[t['priority']], t['task_id']))
    cap = int(float(inputs['preferences']['weekly_study_hour_limit']) * 4)
    preferred = next((float(p['value_hours']) for p in inputs['preferences']['preferences'] if p['type'] == 'session_length'), 2)
    max_block = max(2, int(preferred * 4))
    started = time.monotonic()
    visits = 0
    sessions = []
    used = {}
    allocation = {}
    for t in tasks:
        amount = remaining(t)
        if amount == .25: raise Problem(f'{t["title"]} has 15 minutes remaining, below the 30-minute minimum session. Confirm the workload or adjust the rule first.')
        capacity = sum(max(0, (min(b, moment(t['deadline'])) - a).total_seconds()/3600) for a,b in intervals if a < moment(t['deadline']))
        if capacity + .00001 < amount: raise Problem(f'No feasible plan: {t["title"]} has only {capacity:g} available hours before its deadline but needs {amount:g}. Revise the inputs and try again.', 422)

    def solve(index, rest, gaps):
        nonlocal visits
        visits += 1
        if visits > 45000 or time.monotonic() - started > 4:
            raise Problem('The local scheduling search reached its limit; infeasibility has not been proved. Narrow the task scope or add availability and try again.', 422)
        if index == len(tasks): return True
        task = tasks[index]
        if rest == 0:
            return solve(index + 1, int(remaining(tasks[index+1])*4) if index+1 < len(tasks) else 0, gaps)
        deadline = moment(task['deadline'])
        memory = preferred_by_course.get(task['course_id'])
        positions = sorted(range(len(gaps)), key=lambda pos:(gaps[pos][0].strftime('%A') not in memory['preferred_days'],gaps[pos][0])) if memory else range(len(gaps))
        for pos in positions:
            start, finish = gaps[pos]
            if start >= deadline: continue
            end = min(finish, deadline)
            wk = week_of(start.date().isoformat())
            room = min(int((end-start).total_seconds()/900), cap-used.get(wk, 0), rest, max_block)
            for size in range(room, 1, -1):
                if rest-size == 1: continue
                stop = start + timedelta(minutes=size*15)
                new = gaps[:pos] + ([(stop, finish)] if stop < finish else []) + gaps[pos+1:]
                used[wk] = used.get(wk, 0)+size
                reason = f'Scheduled the remaining work before the {task["deadline"]} deadline while respecting hard time constraints.'
                if memory:
                    reason += (f' Saved preference {memory["preference_id"]} favors this day.' if start.strftime('%A') in memory['preferred_days']
                               else f' Hard constraints took priority over saved preference {memory["preference_id"]}.')
                sessions.append({'session_id':f'G{len(sessions)+1:03d}', 'task_id':task['task_id'],
                                 'date':start.date().isoformat(), 'start_time':start.strftime('%H:%M'), 'end_time':stop.strftime('%H:%M'),
                                 'planned_hours':size/4, 'reason':reason})
                if solve(index, rest-size, new): return True
                sessions.pop(); used[wk] -= size
        return False

    ok = solve(0, int(remaining(tasks[0])*4), intervals)
    if not ok: raise Problem('No complete plan was found under the current availability, weekly limit, and minimum session rule. The approved plan is unchanged.', 422)
    plan = {'plan_id': 'PLAN_'+uuid4().hex[:10], 'status':'proposed', 'proposal_revision':1, 'timezone':'Asia/Singapore', 'sessions':deepcopy(sessions),
            'assumptions':['Synthetic scenario clock: October 14, 2026 at 20:00; planning window: October 15–30.',
                           'Remaining work is total hours times unfinished proportion, rounded up per task to 15 minutes.',
                           'Tasks may be split, have no dependencies, and require sessions of at least 30 minutes.',
                           'Hard constraints take priority; evening study, session length, and early completion are negotiable preferences.',
                           'This phase schedules by deadline and does not claim to optimize all preferences.'],
            'generator':'python_constraint_scheduler', 'search_nodes':visits,
            'used_memory_ids':[m['preference_id'] for m in memories if any(t['course_id']==m['course_id'] for t in tasks)]}
    report = validate_plan(plan, inputs)
    if not report['valid']: raise Problem('The generated plan failed validation. No draft was saved.', 500)
    return plan


def recommend_course(inputs, memories, course_id):
    if course_id not in {c['course_id'] for c in inputs['courses']}:
        raise Problem('Choose a course from the academic data.')
    memories = validate_saved_memories(memories, inputs)
    plan = generate_plan(inputs, memories)
    tasks = {t['task_id']:t for t in inputs['tasks']}
    sessions = sorted((s for s in plan['sessions'] if tasks[s['task_id']]['course_id']==course_id),
                      key=lambda s:(s['date'],s['start_time']))
    used = [m for m in memories if m['course_id']==course_id]
    return {'course_id':course_id, 'sessions':deepcopy(sessions[:5]),
            'saved_preferences_used':deepcopy(used), 'hard_checks_passed':validate_plan(plan,inputs)['valid'],
            'note':'Fresh candidate only; the approved plan and saved academic data were not changed.'}


def preview_memory_impact(inputs, memories, candidate, lock_other_courses=False):
    """Compare two fresh plans on identical inputs before saving a soft preference."""
    validate_saved_memories(memories, inputs)
    updated = [deepcopy(m) for m in memories if m['course_id'] != candidate['course_id']]
    updated.append({**deepcopy(candidate), 'memory_status':'approved'})
    validate_saved_memories(updated, inputs)
    before_plan = generate_plan(inputs, memories)
    after_plan = generate_plan(inputs, updated)
    before_check, after_check = validate_plan(before_plan, inputs), validate_plan(after_plan, inputs)
    tasks = {t['task_id']:t for t in inputs['tasks']}

    def slots(plan, task_id):
        return sorted([{'date':s['date'], 'start_time':s['start_time'], 'end_time':s['end_time'],
                        'hours':s['planned_hours']} for s in plan['sessions'] if s['task_id']==task_id],
                      key=lambda s:(s['date'],s['start_time'],s['end_time']))

    changed = [{'task_id':task_id, 'title':task['title'], 'course_id':task['course_id'],
                'before':slots(before_plan,task_id), 'after':slots(after_plan,task_id)}
               for task_id,task in tasks.items() if slots(before_plan,task_id)!=slots(after_plan,task_id)]
    old_groups = {g['category']:g for g in before_check['warning_groups']}
    new_groups = {g['category']:g for g in after_check['warning_groups']}
    warnings = [{'category':category, 'label':(new_groups.get(category) or old_groups[category])['label'],
                 'before':old_groups.get(category,{}).get('count',0),
                 'after':new_groups.get(category,{}).get('count',0)}
                for category in sorted(old_groups.keys() | new_groups.keys())]

    def favored_hours(plan):
        return sum(float(s['planned_hours']) for s in plan['sessions']
                   if tasks[s['task_id']]['course_id']==candidate['course_id']
                   and moment(s['date']).strftime('%A') in candidate['preferred_days'])

    other_courses_moved = sorted({item['course_id'] for item in changed
                                  if item['course_id'] != candidate['course_id']})
    scope_lock_feasible = not lock_other_courses or not other_courses_moved
    scope_lock_reason = (None if scope_lock_feasible else
                         'The current scheduler cannot satisfy this preference without moving '
                         + ', '.join(other_courses_moved)
                         + '. Keep the lock on and revise availability or workload before saving.')
    return {'basis':'Two newly generated plans from the same academic data; the approved plan is unchanged.',
            'course_id':candidate['course_id'], 'preferred_days':deepcopy(candidate['preferred_days']),
            'preferred_hours_before':favored_hours(before_plan), 'preferred_hours_after':favored_hours(after_plan),
            'changed_tasks':changed, 'warning_comparison':warnings,
            'hard_checks_passed':before_check['valid'] and after_check['valid'],
            'lock_other_courses':bool(lock_other_courses),
            'other_courses_moved':other_courses_moved,
            'scope_lock_feasible':scope_lock_feasible,
            'scope_lock_reason':scope_lock_reason}


def validate_unavailability(change):
    """The model may suggest fields, but Python owns their meaning and bounds."""
    if not isinstance(change, dict) or change.get('kind') != 'unavailable' or change.get('temporary') is not True:
        raise Problem('This stage supports only a one-date unavailable-time change. Please specify the date and times.')
    if set(change) != {'kind', 'date', 'start_time', 'end_time', 'temporary'}:
        raise Problem('The interpreted change has unexpected or missing fields.')
    if not all(isinstance(change[k], str) for k in ('date', 'start_time', 'end_time')):
        raise Problem('Specify one date, start time, and end time.')
    start, end = moment(change['date'], change['start_time']), moment(change['date'], change['end_time'])
    if not moment('2026-10-15') <= start < end <= moment('2026-10-31'):
        raise Problem('The change must be within the October 15–30 simulation window.')
    if start.date() != end.date() or start.minute % 15 or end.minute % 15 or start.second or end.second:
        raise Problem('Use one date and times on 15-minute boundaries.')
    if end - start < timedelta(minutes=30):
        raise Problem('The unavailable period must be at least 30 minutes.')
    return deepcopy(change)


def repair_for_unavailability(approved, inputs, change):
    """Keep unaffected sessions fixed and relocate only intersecting sessions."""
    change = validate_unavailability(change)
    proposed_inputs = deepcopy(inputs)
    proposed_inputs['availability'].append({'date': change['date'], 'start_time': change['start_time'],
                                            'end_time': change['end_time'], 'available': 'No', 'temporary': 'Yes'})
    validate_inputs(proposed_inputs)
    blocked_start, blocked_end = moment(change['date'], change['start_time']), moment(change['date'], change['end_time'])
    affected, fixed = [], []
    for session in approved['sessions']:
        start, end = moment(session['date'], session['start_time']), moment(session['date'], session['end_time'])
        (affected if start < blocked_end and blocked_start < end else fixed).append(deepcopy(session))
    if not affected:
        raise Problem('No approved study sessions overlap that time. The approved plan is unchanged; edit availability directly if you still want to block it.', 422)
    gaps = free_intervals(proposed_inputs)
    for session in fixed:
        start, end = moment(session['date'], session['start_time']), moment(session['date'], session['end_time'])
        next_gaps = []
        for a, b in gaps:
            if end <= a or start >= b: next_gaps.append((a, b)); continue
            if a < start: next_gaps.append((a, start))
            if end < b: next_gaps.append((end, b))
        gaps = next_gaps
    cap = float(inputs['preferences']['weekly_study_hour_limit'])
    weekly_base = {}
    for session in fixed:
        wk = week_of(session['date']); weekly_base[wk] = weekly_base.get(wk, 0) + float(session['planned_hours'])
    tasks = {t['task_id']: t for t in inputs['tasks']}
    affected.sort(key=lambda s: (moment(tasks[s['task_id']]['deadline']), -float(s['planned_hours']), s['session_id']))
    change_week = week_of(change['date'])
    def available_hours(source_inputs):
        return sum((end-start).total_seconds()/3600 for start,end in free_intervals(source_inputs)
                   if week_of(start.date().isoformat()) == change_week)
    before_report = validate_plan(approved, inputs)
    old_by_id = {s['session_id']:s for s in affected}

    def comparison_for(sessions, moved, report):
        changes = [{'session_id':s['session_id'], 'task_id':s['task_id'],
                    'title':tasks[s['task_id']]['title'], 'hours':s['planned_hours'],
                    'before':{'date':old_by_id[s['session_id']]['date'], 'start_time':old_by_id[s['session_id']]['start_time'], 'end_time':old_by_id[s['session_id']]['end_time']},
                    'after':{'date':s['date'], 'start_time':s['start_time'], 'end_time':s['end_time']},
                    'deadline':tasks[s['task_id']]['deadline'], 'reason':s['reason']} for s in moved]
        deadline_review = []
        for task_id in sorted({s['task_id'] for s in affected}):
            task = tasks[task_id]
            before_end = max(moment(s['date'], s['end_time']) for s in approved['sessions'] if s['task_id'] == task_id)
            after_end = max(moment(s['date'], s['end_time']) for s in sessions if s['task_id'] == task_id)
            deadline = moment(task['deadline'])
            deadline_review.append({
                'task_id': task_id, 'title': task['title'], 'deadline': task['deadline'],
                'required_hours': remaining(task),
                'proposed_hours': sum(float(s['planned_hours']) for s in sessions if s['task_id'] == task_id),
                'before_latest_finish': before_end.strftime('%Y-%m-%d %H:%M'),
                'proposed_latest_finish': after_end.strftime('%Y-%m-%d %H:%M'),
                'proposed_slack_hours': round((deadline-after_end).total_seconds()/3600, 2),
                'status': 'deadline_missed' if after_end > deadline else
                          'less_buffer' if after_end > before_end else 'no_new_deadline_pressure',
            })
        return {'moved':changes, 'unchanged_count':len(fixed),
                'moved_hours':sum(float(s['planned_hours']) for s in moved),
                'availability_week':change_week,
                'available_hours_before_change':available_hours(inputs),
                'available_hours_after_change':available_hours(proposed_inputs),
                'deadline_review':deadline_review,
                'before_weekly_hours':before_report['weekly_hours'],
                'after_weekly_hours':report['weekly_hours'], 'hard_checks_passed':True,
                'preference_warnings_before':before_report['warning_groups'],
                'preference_warnings_after':report['warning_groups']}

    strategy_copy = {
        'minimal': ('Minimum disruption',
                    'Keeps every unaffected session fixed and chooses nearby replacement times.',
                    ['Protects the rest of the approved plan', 'Keeps moved work close to its original date'],
                    ['May not preserve every preferred study time'],
                    ['Whether the nearby replacement times are practical for you']),
        'evening': ('Protect evening study',
                    'Prefers replacement slots starting at 18:00 or later.',
                    ['Protects the negotiable evening-study preference', 'Keeps every unaffected session fixed'],
                    ['May use later dates and reduce deadline buffer'],
                    ['Whether later study times fit your energy and commitments']),
        'deadline': ('Protect deadline safety',
                     'Moves affected work into the earliest feasible slots.',
                     ['Maximizes time remaining before affected deadlines', 'Keeps every unaffected session fixed'],
                     ['May add daytime study and conflict with the evening preference'],
                     ['Whether earlier daytime slots are practical for you']),
    }

    def build_strategy(strategy, forbidden):
        weekly, moved, visits = deepcopy(weekly_base), [], 0

        def search(index, open_gaps):
            nonlocal visits
            visits += 1
            if visits > 30000: return False
            if index == len(affected):
                signature = tuple((s['session_id'],s['date'],s['start_time'],s['end_time']) for s in moved)
                return signature not in forbidden
            old = affected[index]; duration = timedelta(hours=float(old['planned_hours']))
            deadline = moment(tasks[old['task_id']]['deadline'])
            candidates = []
            old_start = moment(old['date'], old['start_time'])
            for pos, (a, b) in enumerate(open_gaps):
                last = min(b, deadline) - duration
                current = a
                while current <= last:
                    stop = current + duration
                    wk = week_of(current.date().isoformat())
                    if weekly.get(wk, 0) + float(old['planned_hours']) <= cap + .00001:
                        distance = abs((current-old_start).total_seconds())
                        if strategy == 'evening': score = (current.hour < 18, abs((current.date()-old_start.date()).days), distance, current)
                        elif strategy == 'deadline': score = (current, current.hour < 18, distance)
                        else: score = (abs((current.date()-old_start.date()).days), distance, current.hour < 18, current)
                        candidates.append((score, pos, current, stop, wk))
                    current += timedelta(minutes=15)
            candidates.sort(key=lambda item:item[0])
            for _, pos, start, stop, wk in candidates[:400]:
                a, b = open_gaps[pos]
                new_gaps = open_gaps[:pos] + ([(a, start)] if a < start else []) + ([(stop, b)] if stop < b else []) + open_gaps[pos+1:]
                weekly[wk] = weekly.get(wk, 0) + float(old['planned_hours'])
                new = deepcopy(old)
                new.update({'date':start.date().isoformat(), 'start_time':start.strftime('%H:%M'),
                            'end_time':stop.strftime('%H:%M'),
                            'reason':f'Moved from {old["date"]} {old["start_time"]}–{old["end_time"]} because it overlaps the newly unavailable time; the {strategy} strategy selected this feasible slot before the task deadline.'})
                moved.append(new)
                if search(index+1, new_gaps): return True
                moved.pop(); weekly[wk] -= float(old['planned_hours'])
            return False

        if not search(0, deepcopy(gaps)): return None
        signature = tuple((s['session_id'],s['date'],s['start_time'],s['end_time']) for s in moved)
        new_by_id = {s['session_id']:s for s in moved}
        sessions = [new_by_id.get(s['session_id'], deepcopy(s)) for s in approved['sessions']]
        plan = {'plan_id':'CHANGE_'+uuid4().hex[:10], 'status':'proposed', 'proposal_revision':1,
                'timezone':'Asia/Singapore', 'sessions':sessions,
                'assumptions':['Only sessions overlapping the one-date unavailable period were moved.',
                               'All other approved sessions remain at their original times.',
                               f'The selected repair strategy is {strategy}.',
                               'Python checked availability, fixed classes, deadlines, task workload, session overlap, and weekly capacity.'],
                'generator':f'python_repair_{strategy}', 'search_nodes':visits}
        report = validate_plan(plan, proposed_inputs)
        if not report['valid']: return None
        comparison = comparison_for(sessions, moved, report)
        title, description, helps, costs, unknowns = strategy_copy[strategy]
        return signature, {'strategy_id':strategy, 'title':title, 'description':description,
                           'helps':helps, 'costs':costs, 'still_unknown':unknowns,
                           'recommended':strategy == 'minimal',
                           'recommendation_reason':('Recommended because it changes only the two affected sessions and keeps their replacement times close to the original date.'
                                                    if strategy == 'minimal' else ''),
                           'hard_checks':{'passed':True, 'deadline':True, 'availability':True,
                                          'workload':True, 'weekly_capacity':True},
                           'plan':plan, 'comparison':comparison}

    options, signatures = [], set()
    for strategy in ('minimal','evening','deadline'):
        built = build_strategy(strategy, signatures)
        if built:
            signature, option = built; signatures.add(signature); options.append(option)
    if not options:
        raise Problem('No repair was found while keeping unaffected sessions fixed. The approved plan is unchanged; add availability or revise workload before trying again.', 422)
    selected = options[0]
    return proposed_inputs, selected['plan'], selected['comparison'], options


class Store:
    """Single JSON transaction; HTTP layer serializes access with a process lock."""
    def __init__(self, directory):
        self.directory = Path(directory); self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory/'state.json'
        if self.path.exists():
            self.state = json.loads(self.path.read_text())
            validate_inputs(self.state['inputs'])
            self.state.setdefault('change_proposal', None)
            proposal = self.state.get('change_proposal')
            if proposal and 'options' not in proposal:
                proposal['selected_strategy'] = 'minimal'
                proposal['options'] = [{'strategy_id':'minimal','title':'Minimum disruption',
                                        'description':'Keeps every unaffected session fixed.',
                                        'helps':['Protects the rest of the approved plan'],
                                        'costs':['May not preserve every preferred study time'],
                                        'still_unknown':['Whether the replacement times are practical for you'],
                                        'hard_checks':{'passed':True},
                                        'plan':deepcopy(proposal['plan']),
                                        'comparison':deepcopy(proposal['comparison'])}]
            self.state.setdefault('memory', [])
            self.state.setdefault('memory_proposal', None)
            self.state.setdefault('memory_revision', 1)
            self.state.setdefault('memory_next_id', max([4]+[int(m['preference_id'][1:])+1 for m in self.state['memory']]))
            validate_saved_memories(self.state['memory'], self.state['inputs'])
            self.state['schema_version'] = 2
        else:
            inputs, baseline = load_dataset()
            self.state = {'schema_version':2,'state_version':1,'input_revision':1,'approved_input_revision':1,
                          'inputs':inputs,'approved':baseline,'draft':None,'change_proposal':None,
                          'memory':[],'memory_proposal':None,'memory_revision':1,'memory_next_id':4,
                          'events':[], 'seeded_baseline':True}
            self.event('Sample data loaded', 'Loaded the v1.1 synthetic data and approved baseline; later changes are saved locally.')
            self.save()

    def save(self):
        temp = self.path.with_suffix('.tmp')
        temp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2)+'\n')
        temp.replace(self.path)

    def event(self, action, detail):
        self.state['events'].append({'at':datetime.now(moment(CLOCK).tzinfo).isoformat(timespec='seconds'), 'action':action, 'detail':detail})
        self.state['events'] = self.state['events'][-1000:]

    def view(self):
        out = deepcopy(self.state)
        out['approved_check'] = validate_plan(out['approved'], out['inputs']) if out['approved'] else None
        out['draft_check'] = validate_plan(out['draft'], out['inputs']) if out['draft'] else None
        proposal = out.get('change_proposal')
        out['change_check'] = validate_plan(proposal['plan'], proposal['proposed_inputs']) if proposal else None
        out['approved_stale'] = out['approved_input_revision'] != out['input_revision']
        out['remaining_hours'] = {t['task_id']:remaining(t) for t in out['inputs']['tasks']}
        out['simulation_time'] = CLOCK
        return out

    def mutate(self, action, data):
        if data.get('state_version') != self.state['state_version']:
            raise Problem('The data changed in another window. Refresh and try again.', 409)
        before = deepcopy(self.state)
        try:
            self._change(action, data)
            self.state['state_version'] += 1
            self.save()
        except Exception:
            self.state = before
            raise
        return self.view()

    def _change(self, action, data):
        s = self.state
        if action == 'inputs':
            updated = validate_inputs(deepcopy(data['inputs']))
            if updated == s['inputs']: return
            validate_saved_memories(s['memory'], updated)
            s['inputs'] = updated; s['input_revision'] += 1; s['draft'] = None; s['change_proposal'] = None; s['memory_proposal'] = None
            self.event('Academic data updated', 'The previous draft was invalidated; generate and review a new draft. The approved plan was preserved.')
        elif action == 'import':
            kind = data.get('kind')
            if kind not in KINDS or not isinstance(data.get('content'), str): raise Problem('Unsupported CSV type.')
            reader = csv.DictReader(io.StringIO(data['content'].lstrip('\ufeff')))
            if reader.fieldnames != KINDS[kind]: raise Problem('CSV headers and column order must match the original dataset.')
            inputs = deepcopy(s['inputs']); inputs[kind] = list(reader)
            self._change('inputs', {'inputs':inputs})
        elif action == 'generate':
            draft = generate_plan(s['inputs'], s['memory'])
            draft.update({'base_plan_id':s['approved']['plan_id'] if s['approved'] else None,
                          'base_revision':s['approved'].get('revision',1) if s['approved'] else 0,
                          'input_revision':s['input_revision'], 'memory_revision':s['memory_revision']})
            s['draft'] = draft; s['change_proposal'] = None
            self.event('Draft generated', f'{draft["plan_id"]} · Passed hard-constraint checks and awaits your review.')
        elif action in ['edit', 'reject', 'approve']:
            draft = s['draft']
            if not draft or data.get('plan_id') != draft['plan_id'] or data.get('proposal_revision') != draft['proposal_revision']:
                raise Problem('The draft version changed. This action cannot use an older version.', 409)
            if action == 'reject':
                self.event('Draft rejected', f'{draft["plan_id"]}; the approved plan is unchanged.'); s['draft'] = None
            elif action == 'edit':
                changes = data.get('session')
                if not isinstance(changes, dict): raise Problem('Invalid session data.')
                old = next((x for x in draft['sessions'] if x['session_id'] == changes.get('session_id')), None)
                if old is None: raise Problem('Study session not found.')
                old.update({k:changes[k] for k in ['date','start_time','end_time']})
                old['planned_hours'] = (moment(old['date'],old['end_time'])-moment(old['date'],old['start_time'])).total_seconds()/3600
                old['reason'] = 'Manually changed by the user; all checks must pass again before approval.'
                draft['proposal_revision'] += 1; draft.pop('explanation', None)
                self.event('Draft edited', f'Revision {draft["proposal_revision"]}; approval of the previous revision is no longer valid.')
            else:
                if draft['input_revision'] != s['input_revision']: raise Problem('This draft uses outdated data. Generate a new draft.',409)
                if draft.get('memory_revision',1) != s['memory_revision']: raise Problem('Saved preferences changed. Generate a new draft.',409)
                if draft['base_revision'] != s['approved'].get('revision',1): raise Problem('The approved plan version changed. Generate a new draft.',409)
                report = validate_plan(draft, s['inputs'])
                if not report['valid']: raise Problem('Cannot approve: '+ '; '.join(report['errors'][:4]),422)
                approved = deepcopy(draft)
                approved.update({'status':'approved','revision':draft['base_revision']+1,'approved_at':datetime.now(moment(CLOCK).tzinfo).isoformat()})
                s['approved'] = approved; s['approved_input_revision'] = s['input_revision']; s['draft'] = None; s['seeded_baseline'] = False
                self.event('Plan approved', f'{approved["plan_id"]} · Revision {approved["revision"]}; saved locally.')
        elif action == 'propose_change':
            change = validate_unavailability(data.get('change'))
            if s['approved_input_revision'] != s['input_revision']:
                raise Problem('The approved plan uses older academic data. Approve a current plan before requesting a minimal repair.', 409)
            if not validate_plan(s['approved'], s['inputs'])['valid']:
                raise Problem('The approved plan has hard-constraint issues. Correct it before requesting a change.', 422)
            proposed_inputs, plan, comparison, options = repair_for_unavailability(s['approved'], s['inputs'], change)
            plan.update({'base_plan_id':s['approved']['plan_id'], 'base_revision':s['approved'].get('revision',1),
                         'input_revision':s['input_revision']})
            for option in options:
                option['plan'].update({'base_plan_id':s['approved']['plan_id'],
                                       'base_revision':s['approved'].get('revision',1),
                                       'input_revision':s['input_revision']})
            s['change_proposal'] = {'request_text':data.get('request_text',''), 'interpretation':change,
                                    'interpretation_source':data.get('source','unknown'), 'proposed_inputs':proposed_inputs,
                                    'selected_strategy':options[0]['strategy_id'], 'options':options,
                                    'plan':plan, 'comparison':comparison}
            self.event('Change proposed', f'{len(options)} distinct repair strategies · {len(comparison["moved"])} affected sessions; no approved data changed.')
        elif action == 'select_change_option':
            proposal = s.get('change_proposal')
            if not proposal: raise Problem('Request a change proposal first.')
            strategy_id = data.get('strategy_id')
            option = next((item for item in proposal.get('options',[]) if item['strategy_id']==strategy_id),None)
            if option is None: raise Problem('That repair option is no longer available. Refresh and try again.',409)
            proposal['selected_strategy'] = strategy_id
            proposal['plan'] = deepcopy(option['plan'])
            proposal['comparison'] = deepcopy(option['comparison'])
            proposal.pop('explanation',None)
            self.event('Repair strategy selected', f'{option["title"]} · Still pending approval; no approved data changed.')
        elif action in ('approve_change', 'reject_change'):
            proposal = s.get('change_proposal')
            if not proposal or data.get('plan_id') != proposal['plan']['plan_id'] or data.get('proposal_revision') != proposal['plan']['proposal_revision']:
                raise Problem('The change proposal version changed. Refresh before deciding.', 409)
            if action == 'reject_change':
                s['change_proposal'] = None
                self.event('Change rejected', 'The approved plan and academic data were preserved.')
            else:
                plan = proposal['plan']
                if plan['input_revision'] != s['input_revision'] or plan['base_revision'] != s['approved'].get('revision',1):
                    raise Problem('The approved data changed. Request a fresh proposal.', 409)
                proposed_inputs = validate_inputs(proposal['proposed_inputs'])
                check = validate_plan(plan, proposed_inputs)
                if not check['valid']: raise Problem('Cannot approve: '+ '; '.join(check['errors'][:4]), 422)
                approved = deepcopy(plan)
                approved.update({'status':'approved', 'revision':plan['base_revision']+1,
                                 'approved_at':datetime.now(moment(CLOCK).tzinfo).isoformat()})
                s['inputs'] = deepcopy(proposed_inputs)
                s['input_revision'] += 1
                s['approved_input_revision'] = s['input_revision']
                s['approved'] = approved
                s['change_proposal'] = None
                s['draft'] = None
                s['seeded_baseline'] = False
                self.event('Change approved', f'{approved["plan_id"]} · Revision {approved["revision"]}; unavailable time and repaired plan saved together.')
        elif action == 'propose_memory':
            candidate = validate_memory_candidate(data.get('candidate'), s['inputs'])
            existing = next((m for m in s['memory'] if m['course_id']==candidate['course_id']), None)
            target = data.get('preference_id')
            if target and (not existing or target != existing['preference_id']):
                raise Problem('The saved preference to edit was not found.',404)
            if existing and existing['preferred_days']==candidate['preferred_days']:
                raise Problem('That preference is already saved.')
            preference_id = existing['preference_id'] if existing else f'P{s["memory_next_id"]:02d}'
            entry = {'preference_id':preference_id, **candidate,
                     'description':memory_description(candidate),'scope':'long_term','memory_status':'pending'}
            lock_other_courses = data.get('lock_other_courses') is True
            impact = preview_memory_impact(s['inputs'], s['memory'], entry, lock_other_courses)
            s['memory_proposal'] = {'proposal_id':'MEM_'+uuid4().hex[:10], 'action':'replace' if existing else 'add',
                                    'before':deepcopy(existing),'candidate':entry,
                                    'request_text':str(data.get('request_text',''))[:1000],
                                    'base_memory_revision':s['memory_revision'],
                                    'base_input_revision':s['input_revision'], 'impact':impact,
                                    'lock_other_courses':lock_other_courses}
            self.event('Memory proposed', f'{preference_id} · Awaiting approval; saved preferences are unchanged.')
        elif action in ('approve_memory','reject_memory'):
            proposal = s['memory_proposal']
            if not proposal or data.get('proposal_id') != proposal['proposal_id']:
                raise Problem('The memory proposal changed. Refresh before deciding.',409)
            if action == 'reject_memory':
                s['memory_proposal'] = None
                self.event('Memory rejected', 'Saved preferences were not changed.')
            else:
                if proposal['base_memory_revision'] != s['memory_revision']:
                    raise Problem('Saved preferences changed. Request a new memory proposal.',409)
                if proposal.get('base_input_revision') != s['input_revision'] or not proposal.get('impact'):
                    raise Problem('Academic data or the preview changed. Review a new memory comparison.',409)
                if proposal.get('lock_other_courses') and not proposal['impact'].get('scope_lock_feasible'):
                    raise Problem(proposal['impact']['scope_lock_reason'],422)
                entry = deepcopy(proposal['candidate']); entry['memory_status']='approved'
                validate_memory_candidate({k:entry[k] for k in ('type','course_id','preferred_days')},s['inputs'])
                if proposal['action']=='replace':
                    matches = [i for i,m in enumerate(s['memory']) if m['preference_id']==entry['preference_id']]
                    if len(matches)!=1 or s['memory'][matches[0]]!=proposal['before']:
                        raise Problem('The saved preference changed. Request a new edit.',409)
                    s['memory'][matches[0]] = entry
                else:
                    s['memory'].append(entry)
                    s['memory_next_id'] += 1
                validate_saved_memories(s['memory'],s['inputs'])
                s['memory_revision'] += 1; s['memory_proposal'] = None; s['draft'] = None
                self.event('Memory approved', f'{entry["preference_id"]} · Used in future draft generation; approved plan unchanged.')
        elif action == 'delete_memory':
            preference_id = data.get('preference_id')
            old = next((m for m in s['memory'] if m['preference_id']==preference_id), None)
            if old is None: raise Problem('Saved preference not found.',404)
            s['memory'] = [m for m in s['memory'] if m['preference_id'] != preference_id]
            if s['memory_proposal'] and s['memory_proposal']['candidate']['preference_id']==preference_id:
                s['memory_proposal'] = None
            s['memory_revision'] += 1; s['draft'] = None
            self.event('Memory deleted', f'{preference_id} · Future drafts no longer use this preference; approved plan unchanged.')
        else: raise Problem('Unsupported action.',404)
