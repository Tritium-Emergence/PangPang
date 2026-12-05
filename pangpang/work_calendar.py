"""Read-only work projections. No scheduler, authority or business state of our own.

Pages share an immutable, short-lived in-memory read snapshot. This is query
pagination, not durable state: expiry demands a new read rather than mixing pages
from different revisions. Only the operator HTTP API exposes this projection.
"""
import copy
import json
import time
import sqlite3
import uuid
from contextlib import closing
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from .attention import WORK_TERMINAL, project as attention, work_progress_phase
from .activity import task_reachability
from .project_status import effective_status
from .store import Fault, digest

CACHE_TTL = 120
CACHE_SIZE = 4
PREVIEW_LIMIT = 10000


def _rows(db, kind, fields):
    # Field names are code constants, never request input. Avoid loading model
    # histories, tool logs, credentials and executor output into a calendar read.
    args = ','.join("'%s',json_extract(data,'$.%s')" % (f, f) for f in fields)
    return [json.loads(row[0]) for row in db.execute(
        "SELECT json_object(" + args + ") FROM objects WHERE kind=? ORDER BY created,id", (kind,))]


def _day(stamp, tz):
    return datetime.fromtimestamp(stamp, tz).date().isoformat() if stamp is not None else None


def _title(value):
    return str(value or '').strip().split('\n', 1)[0][:100]


def _status(work, state, tasks, turns):
    terminal = {'delivered': 'delivered', 'failed': 'failed', 'cancelled': 'cancelled',
                'linked': 'linked', 'archived': 'archived'}
    if work.get('status') in terminal:
        return terminal[work['status']]
    if any(t.get('status') == 'unknown' for t in tasks):
        return 'unknown'
    if state == 'needs_attention':
        return 'attention'
    if work.get('status') == 'blocked':
        return 'blocked'
    if state in ('blocked', 'unknown'):
        return state
    if any(t.get('status') in ('running', 'starting', 'cancel_requested') for t in tasks + turns):
        return 'running'
    if any(t.get('status') == 'queued' for t in tasks + turns):
        return 'queued'
    return 'waiting' if state == 'working' else 'ready'


def _build(service, start, end, timezone):
    from .service import next_run, zone
    tz = zone(timezone)
    now = time.time()
    today = _day(now, tz)
    # A dedicated read-only WAL transaction gives one consistent revision without
    # holding the writer's Store lock during scans or JSON decode. Close it before
    # aggregation so an old reader cannot retain the WAL during UI pagination.
    uri = (service.data / 'bots.db').as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.execute('BEGIN')
        seq = db.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone()
        revision = seq[0] if seq else 0
        all_works = _rows(db, 'work', ('id', 'owner_bot_id', 'goal', 'status', 'kind', 'room',
            'parent_work_id', 'project_id', 'routine_id', 'created', 'scheduled_for', 'checkpoint', 'cancel_requested', 'error'))
        works = [w for w in all_works if w.get('kind') != 'dreaming' and not w.get('room')]
        tasks = _rows(db, 'task', ('id', 'work_id', 'status', 'created', 'started', 'ended', 'error', 'host_id', 'activity'))
        turns = _rows(db, 'turn', ('id', 'work_id', 'status', 'recovery_dispatched', 'started', 'ended'))
        exchanges = _rows(db, 'exchange', ('id', 'work_id', 'source_work_id', 'target_work_id', 'status',
                                            'source_bot_id', 'target_bot_id', 'summary', 'request', 'created'))
        notes = _rows(db, 'notification', ('id', 'work_id', 'kind', 'read'))
        projects = _rows(db, 'project', ('id', 'title', 'goal', 'owner_bot_id', 'lead_bot_id',
            'status', 'target_date', 'created'))
        bots = _rows(db, 'bot', ('id', 'kind', 'name', 'role', 'instructions', 'model_profile_id'))
        policies = {b['id']: b for b in bots}
        routines = [service.routine_review(r, owner_policy=policies.get(r['owner_bot_id'], {}))
                    for row in db.execute("SELECT data FROM objects WHERE kind='routine' ORDER BY created,id")
                    for r in [json.loads(row[0])]]
        runs = _rows(db, 'routine_run', ('id', 'routine_id', 'work_id', 'scheduled_for',
            'schedule_version', 'reason', 'outcome', 'coalesce_reason', 'created'))
        events = [json.loads(row[0]) for row in db.execute(
            "SELECT data FROM objects WHERE kind='calendar_event' AND json_extract(data,'$.deleted')=0 ORDER BY created,id")]
        changes = _rows(db, 'project_status_change', ('id', 'project_id', 'from', 'to', 'time', 'reason'))
        artifacts = _rows(db, 'artifact', ('id', 'path', 'name', 'size', 'host_id', 'work_id', 'source', 'rel'))
    # Calendar scope: a Work is a calendar object only if it (or an ancestor via
    # parent_work_id) is attributed to an existing Project or Routine. Plain chat
    # works and their delegated subtrees stay in chat. The ancestor walk uses the
    # unfiltered set so excluding a chat parent cannot promote its children to
    # orphan roots, and attributed room/dreaming ancestors still count.
    all_by_work = {w['id']: w for w in all_works}
    attributed_project_ids = {p['id'] for p in projects}
    attributed_routine_ids = {r['id'] for r in routines}

    def attributed(work):
        seen = set()
        while work is not None and work['id'] not in seen:
            seen.add(work['id'])
            if (work.get('project_id') in attributed_project_ids
                    or work.get('routine_id') in attributed_routine_ids):
                return True
            work = all_by_work.get(work.get('parent_work_id'))
        return False

    works = [w for w in works if attributed(w)]
    states, _ = attention(works, turns, tasks, exchanges, routines, notes, [], now=now)
    by_work = {w['id']: w for w in works}
    by_routine = {r['id']: r for r in routines}
    by_project = {p['id']: p for p in projects}
    bot_names = {b['id']: b.get('name') for b in bots}
    task_map, turn_map, note_map, artifact_map, exchange_map = (defaultdict(list) for _ in range(5))
    for exchange in exchanges:
        exchange['source_name'] = bot_names.get(exchange.get('source_bot_id'), exchange.get('source_bot_id'))
        exchange['target_name'] = bot_names.get(exchange.get('target_bot_id'), exchange.get('target_bot_id'))
        for wid in {exchange.get('work_id'), exchange.get('source_work_id'), exchange.get('target_work_id')} - {None}:
            exchange_map[wid].append(exchange)
    for artifact in artifacts:
        artifact_map[artifact.get('work_id')].append(artifact)
    for t in tasks:
        fact = task_reachability(service, t, t.get('activity'))
        if fact:
            t['reachability'] = fact
        task_map[t.get('work_id')].append(t)
    for t in turns:
        turn_map[t.get('work_id')].append(t)
    for n in notes:
        if not n.get('read') and n.get('kind') in ('result', 'peer_message'):
            note_map[n.get('work_id')].append(n['id'])

    def root_id(work):
        seen = set()
        while work.get('parent_work_id') in by_work and work['id'] not in seen:
            seen.add(work['id'])
            work = by_work[work['parent_work_id']]
        return work['id']

    items, calendar, roots = {}, [], []
    def put(item, root=False):
        items[item['key']] = item
        if root:
            roots.append(item['key'])
        return item

    for p in projects:
        owner = p.get('owner_bot_id') or p.get('lead_bot_id')
        put({'key': 'project:' + p['id'], 'id': p['id'], 'type': 'project', 'title': p['title'],
             'owner_bot_id': owner, 'owner': bot_names.get(owner, owner), 'status': effective_status(p),
             'date': p.get('target_date'), 'description': p.get('goal'), 'current_state': True}, True)
        if p.get('target_date') and start <= p['target_date'] <= end:
            calendar.append({'key': 'target:' + p['id'], 'detail_key': 'project:' + p['id'],
                'type': 'project', 'date': p['target_date'], 'time': '', 'title': p['title'],
                'status': 'target', 'project_id': p['id']})

    for r in routines:
        pid = r.get('display_project_id')
        parent = 'project:' + pid if pid in by_project else None
        state = ('approval' if r.get('approval_state') != 'approved' else
                 'enabled' if r.get('active') else
                 'ended' if r.get('schedule', {}).get('type') == 'one-shot' and (r.get('last_run_at') or r.get('last_manual_run_at')) else 'paused')
        put({'key': 'routine:' + r['id'], 'id': r['id'], 'type': 'routine',
             'title': r.get('title') or _title(r.get('instruction')), 'owner_bot_id': r['owner_bot_id'],
             'owner': bot_names.get(r['owner_bot_id'], r['owner_bot_id']), 'status': state,
             'parent': parent, 'date': _day(r.get('next_run_at'), tz), 'routine': r}, not parent)

    for w in works:
        wid = w['id']
        parent = ('work:' + w['parent_work_id'] if w.get('parent_work_id') in by_work else
                  'routine:' + w['routine_id'] if w.get('routine_id') in by_routine else
                  'project:' + w['project_id'] if w.get('project_id') in by_project else None)
        status = _status(w, states[wid], task_map[wid], turn_map[wid])
        w['attention'] = states[wid]
        w['progress_phase'] = work_progress_phase(w, task_map[wid])
        started = [t['started'] for t in task_map[wid] + turn_map[wid] if t.get('started')]
        ended = [t['ended'] for t in task_map[wid] + turn_map[wid] if t.get('ended')]
        put({'key': 'work:' + wid, 'id': wid, 'type': 'work', 'title': _title(w.get('goal')),
             'owner_bot_id': w['owner_bot_id'], 'owner': bot_names.get(w['owner_bot_id'], w['owner_bot_id']),
             'status': status, 'attention': states[wid], 'unread': bool(note_map[wid]),
             'notification_ids': note_map[wid], 'root_work_id': root_id(w), 'parent': parent,
             'date': _day(w.get('scheduled_for') or w.get('created'), tz),
             'date_basis': 'scheduled' if w.get('scheduled_for') else 'created',
             'work': w, 'task_ids': [t['id'] for t in task_map[wid]],
             'artifacts': artifact_map[wid],
             'exchanges': exchange_map[wid],
             'can_stop': w.get('status') not in WORK_TERMINAL and not w.get('cancel_requested'),
             'can_continue': w.get('kind') == 'conversation' and not w.get('parent_work_id'),
             'actual_started': min(started) if started else None, 'last_execution_ended': max(ended) if ended else None,
             'stopping': bool(w.get('cancel_requested')), 'reason': w.get('error'),
             'recovery_required': any(t.get('status') == 'unknown' for t in task_map[wid]),
             'needs_input': any(t.get('status') == 'awaiting_approval' for t in task_map[wid])}, not parent)

    covered = set()
    for run in runs:
        w = items.get('work:' + str(run.get('work_id')))
        r = items.get('routine:' + run['routine_id'])
        stamp = run.get('scheduled_for')
        day = _day(stamp, tz)
        if w:
            covered.add(w['id'])
            w['occurrence_key'] = 'run:' + run['id']
            w['routine_id'] = run['routine_id']
            w['date'] = day
            w['scheduled_for'] = stamp
            w['date_basis'] = 'scheduled' if stamp is not None else 'created'
        row = {'key': 'run:' + run['id'], 'id': run['id'], 'detail_key': w['key'] if w else 'run:' + run['id'],
               'type': 'run', 'routine_id': run['routine_id'], 'work_id': run.get('work_id'),
               'parent': 'routine:' + run['routine_id'], 'date': day, 'scheduled_for': stamp,
               'time': datetime.fromtimestamp(stamp, tz).strftime('%H:%M') if stamp is not None else '',
               'title': r['title'] if r else _title(w.get('title') if w else run['routine_id']),
               'status': 'coalesced' if run.get('outcome') == 'coalesced' else w['status'] if w else 'unknown',
               'unread': bool(w and w['unread']), 'reason': run.get('coalesce_reason'),
               'manual': str(run.get('reason', '')).startswith('manual'), 'schedule_version': run.get('schedule_version')}
        put(row)
        if day and start <= day <= end:
            calendar.append(row)
    for w in works:
        row = items['work:' + w['id']]
        if w['id'] not in covered and row['date'] and start <= row['date'] <= end:
            calendar.append({**row, 'detail_key': row['key'], 'time': ''})
        # Continuation references do not create another run or started-work count.
        if row['date'] and row['actual_started']:
            executing = any(t.get('status') in ('running', 'starting', 'cancel_requested')
                            for t in task_map[w['id']] + turn_map[w['id']])
            last = max(_day(row['last_execution_ended'], tz) or row['date'],
                       today if executing or row['status'] in ('running', 'queued', 'waiting') else row['date'])
            day = max(start, (date.fromisoformat(row['date']) + timedelta(days=1)).isoformat())
            while day <= min(last, end):
                calendar.append({'key': row['key'] + '@' + day, 'detail_key': row['key'],
                    'type': 'continuation', 'date': day, 'time': '', 'title': row['title'],
                    'status': row['status'], 'unread': row['unread'], 'continued_from': row['date']})
                day = (date.fromisoformat(day) + timedelta(days=1)).isoformat()

    # Advance the scheduler's current anchor, never midnight or current revision.
    # Far-past intervals can be skipped arithmetically with the identical step.
    preview_complete = True
    preview_total = 0
    earliest = {}
    for run in runs:
        if run.get('scheduled_for') is None or str(run.get('reason', '')).startswith('manual'):
            continue
        version_key = (run['routine_id'], run.get('schedule_version') or 0)
        earliest[version_key] = min(earliest.get(version_key, run['scheduled_for']), run['scheduled_for'])
    anchors = {r['id']: r.get('schedule_anchor') or earliest.get((r['id'], r.get('schedule_version', 0)), r.get('next_run_at')) for r in routines}

    def slot_identity(rid, version, stamp):
        routine = by_routine.get(rid, {})
        schedule = routine.get('schedule', {})
        anchor = anchors.get(rid)
        if schedule.get('type') == 'interval' and anchor is not None and version == routine.get('schedule_version', 0):
            # Sequence ordinal avoids accumulated float error at millisecond
            # rounding boundaries; range skipping and scheduler advancement agree.
            return rid, version, round((stamp - anchor) / (schedule['minutes'] * 60 + .001))
        return rid, version, round(stamp, 3)

    realized = {slot_identity(r['routine_id'], r.get('schedule_version') or 0, r['scheduled_for'])
                for r in runs if r.get('scheduled_for') is not None and not str(r.get('reason', '')).startswith('manual')}
    begin_ts = datetime.combine(date.fromisoformat(start), datetime.min.time(), tz).timestamp()
    end_ts = datetime.combine(date.fromisoformat(end) + timedelta(days=1), datetime.min.time(), tz).timestamp()
    for r in routines:
        at = r.get('next_run_at')
        if not r.get('active') or r.get('approval_state') != 'approved' or at is None:
            continue
        if preview_total >= PREVIEW_LIMIT:
            preview_complete = False
            break
        schedule = r['schedule']
        if schedule.get('type') == 'interval' and at < begin_ts:
            step = schedule['minutes'] * 60 + .001
            at += max(0, int((begin_ts - at) // step)) * step
        elif at < begin_ts and schedule.get('type') in ('daily', 'weekly'):
            at = next_run(schedule, r['timezone'], begin_ts - .001)
        count = 0
        while at is not None and at < end_ts:
            if at >= begin_ts:
                count += 1
                if count > 3000:
                    preview_complete = False
                    break
                if preview_total >= PREVIEW_LIMIT:
                    preview_complete = False
                    break
                identity = slot_identity(r['id'], r.get('schedule_version', 0), at)
                key = 'preview:' + digest(identity)
                if identity not in realized:
                    preview_total += 1
                    calendar.append({'key': key, 'detail_key': 'routine:' + r['id'], 'type': 'preview',
                    'routine_id': r['id'], 'title': items['routine:' + r['id']]['title'], 'scheduled_for': at,
                    'date': _day(at, tz), 'time': datetime.fromtimestamp(at, tz).strftime('%H:%M'),
                    'status': 'overdue' if at <= now else 'planned', 'schedule_version': r.get('schedule_version', 0)})
            at = next_run(schedule, r['timezone'], at + .001)

    for event in events:
        key = 'event:' + event['id']
        parent = 'project:' + event['project_id'] if event.get('project_id') in by_project else None
        put({'key': key, 'id': event['id'], 'type': 'event', 'title': event['title'],
             'date': event['start'][:10], 'status': 'event', 'parent': parent, 'event': event}, not parent)
        # Events currently store wall time in Asia/Shanghai; timed events convert
        # to the query zone, all-day dates stay calendar dates. End is exclusive
        # for timed events, inclusive for existing all-day records.
        first, last = event['start'][:10], event['end'][:10]
        event_time = ''
        if not event['all_day']:
            a = datetime.fromisoformat(event['start']).replace(tzinfo=zone(event['timezone'])).astimezone(tz)
            b = datetime.fromisoformat(event['end']).replace(tzinfo=zone(event['timezone'])).astimezone(tz)
            first, last = a.date().isoformat(), (b - timedelta(microseconds=1)).date().isoformat()
            event_time = a.strftime('%H:%M')
        day = max(first, start)
        while day <= min(last, end):
            calendar.append({'key': key + '@' + day, 'detail_key': key, 'type': 'event',
                'title': event['title'], 'date': day, 'time': event_time if day == first else '', 'status': 'event'})
            day = (date.fromisoformat(day) + timedelta(days=1)).isoformat()

    focus = {'mine': [], 'running': [], 'exceptions': [], 'unread': []}
    for item in items.values():
        if item['type'] != 'work':
            continue
        if item['needs_input']:
            focus['mine'].append(item['key'])
        if item['status'] in ('running', 'queued', 'waiting'):
            focus['running'].append(item['key'])
        if item['status'] in ('failed', 'unknown', 'blocked') or item['recovery_required']:
            focus['exceptions'].append(item['key'])
        if item['unread']:
            focus['unread'].append(item['key'])
    # Plan approvals are different objects, reported explicitly, never fake Works.
    approvals = [i['key'] for i in items.values() if i['type'] == 'routine' and i['status'] == 'approval']
    focus['mine'] += approvals
    summary = {k: {'work_count': len({items[key]['root_work_id'] for key in keys if items[key]['type'] == 'work'}),
                   'plan_count': sum(items[key]['type'] == 'routine' for key in keys)} for k, keys in focus.items()}
    children = defaultdict(list)
    for item in items.values():
        # Run rows retain coalesced slots; a Routine's Work is represented by its
        # run, not counted for a second time alongside the same occurrence.
        if item.get('parent') and not (item['type'] == 'work' and item['id'] in covered and item['parent'].startswith('routine:')):
            children[item['parent']].append(item['key'])
    for item in items.values():
        if item['type'] == 'run' and item.get('work_id'):
            children[item['key']] = children.get('work:' + item['work_id'], [])
        item['child_count'] = len(children[item['key']])
    for parent, keys in children.items():
        keys.sort(key=lambda key: (items[key].get('scheduled_for') or
                  items[key].get('work', {}).get('created') or 0, key), reverse=True)
    # Full routine history is grouped independently from the calendar range.
    # The same run identities remain reachable under each day group.
    for routine in routines:
        parent = 'routine:' + routine['id']
        groups_by_day = defaultdict(list)
        other = []
        for key in children[parent]:
            row = items[key]
            if row['type'] == 'run':
                groups_by_day[row['date']].append(key)
            else:
                other.append(key)
        day_keys = []
        for day, keys in sorted(groups_by_day.items(), reverse=True):
            key = 'history:' + routine['id'] + '@' + str(day)
            states = dict(Counter(items[k]['status'] for k in keys))
            put({'key': key, 'type': 'history', 'routine_id': routine['id'], 'title': items[parent]['title'], 'date': day,
                 'status': items[keys[0]]['status'], 'states': states, 'count': len(keys),
                 'scheduled_for': items[keys[0]].get('scheduled_for'), 'parent': parent,
                 'child_count': len(keys)})
            children[key] = keys
            day_keys.append(key)
        children[parent] = day_keys + other
        items[parent]['child_count'] = len(children[parent])
    # Attention still counts unique root works, but high-frequency results are
    # grouped for browsing. Summary counts above deliberately stay unchanged.
    for category, keys in focus.items():
        grouped, compact_keys = defaultdict(list), []
        for key in keys:
            row = items[key]
            if row['type'] == 'work' and row.get('routine_id') and row.get('date'):
                grouped[(row['routine_id'], row['date'])].append(key)
            else:
                compact_keys.append(key)
        for (rid, day), related in sorted(grouped.items(), key=lambda pair: pair[0][1], reverse=True):
            if len(related) == 1:
                compact_keys.extend(related)
                continue
            key = 'focus:' + category + ':' + rid + '@' + day
            states = dict(Counter(items[k]['status'] for k in related))
            put({'key': key, 'type': 'history', 'routine_id': rid, 'title': items.get('routine:' + rid, {}).get('title', rid),
                 'date': day, 'status': items[related[0]]['status'], 'states': states,
                 'count': len(related), 'child_count': len(related)})
            children[key] = related
            compact_keys.append(key)
        focus[category] = compact_keys
    # Each actual work contributes once to an ancestor's summary. Task attempts
    # and coalesced slots are not completed works.
    descendants = defaultdict(set)
    for row in items.values():
        if row['type'] != 'work':
            continue
        parent, seen = row.get('parent'), set()
        while parent in items and parent not in seen:
            seen.add(parent)
            descendants[parent].add(row['key'])
            parent = items[parent].get('parent')
    for item in items.values():
        if item['type'] not in ('project', 'routine'):
            continue
        related = [items[key] for key in descendants[item['key']]]
        item['work_states'] = dict(Counter(row['status'] for row in related))
        item['unread_count'] = sum(bool(row['unread']) for row in related)
        history_rows = [items[key] for key in children[item['key']] if items[key]['type'] in ('run', 'history')]
        item['last_status'] = history_rows[0]['status'] if history_rows else None
    groups = defaultdict(list)
    for row in calendar:
        groups[row['date']].append(row)
    counts = {}
    for day, rows in groups.items():
        counts[day] = {'entries': len(rows), 'slots': sum(r['type'] == 'run' for r in rows),
            'started_work_count': len({r['work_id'] for r in rows if r.get('work_id')}),
            'coalesced_count': sum(r['status'] == 'coalesced' for r in rows),
            'states': dict(Counter(r['status'] for r in rows))}
    # Historical project statuses only when there is a recorded change at/before
    # the selected day; absent history stays explicitly unknown.
    history = defaultdict(list)
    for change in changes:
        history[change['project_id']].append(change)
    for key in roots:
        if items[key]['type'] == 'project':
            items[key]['status_history'] = sorted(history[items[key]['id']], key=lambda c: c['time'])
            items[key]['created'] = by_project[items[key]['id']].get('created')
    calendar.sort(key=lambda r: (r['date'], r.get('time', ''), r['key']))
    occurrences, compact = defaultdict(list), []
    for row in calendar:
        if row.get('routine_id'):
            occurrences['group:' + row['routine_id'] + '@' + row['date']].append(row)
        else:
            compact.append(row)
    for key, rows in occurrences.items():
        states = dict(Counter(r['status'] for r in rows))
        compact.append({'key': key, 'detail_key': 'routine:' + rows[0]['routine_id'],
            'type': 'group', 'routine_id': rows[0]['routine_id'], 'date': rows[0]['date'],
            'title': rows[0]['title'], 'time': rows[0].get('time', ''), 'count': len(rows),
            'states': states, 'status': next((s for s in ('failed', 'unknown', 'attention', 'blocked', 'running',
                'queued', 'waiting', 'overdue', 'planned', 'delivered', 'coalesced') if s in states), rows[0]['status']),
            'slot_count': sum(r['type'] == 'run' for r in rows),
            'started_work_count': len({r['work_id'] for r in rows if r.get('work_id')}),
            'coalesced_count': states.get('coalesced', 0),
            'preview_count': sum(r['type'] == 'preview' for r in rows)})
    compact.sort(key=lambda r: (r['date'], r.get('time', ''), r['key']))
    return {'as_of': now, 'revision': revision, 'today': today, 'timezone': timezone,
            'from': start, 'to': end, 'complete': True, 'preview_complete': preview_complete,
            'items': items, 'calendar': compact, 'occurrences': dict(occurrences), 'roots': roots, 'children': dict(children),
            'focus': focus, 'summary': summary, 'days': counts}


def query(service, params):
    value = lambda key, default=None: params.get(key, [default])[0]
    try:
        limit = int(value('limit', '100'))
        offset = int(value('offset', '0'))
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError()
    except (TypeError, ValueError):
        raise Fault('invalid_work_calendar_query', 400) from None
    mode = value('mode', 'calendar')
    if mode not in ('calendar', 'roots', 'children', 'focus', 'detail', 'occurrences', 'progress'):
        raise Fault('invalid_work_calendar_query', 400)
    # Cache serialization is separate from the Store lock: aggregation and
    # response copying must not block scheduler/receipt commits.
    with service._calendar_read_lock:
        cache = getattr(service, '_calendar_reads', None)
        if cache is None:
            cache = service._calendar_reads = {}
        for key in list(cache):
            if cache[key][0] < time.monotonic():
                del cache[key]
        token = value('snapshot')
        if token:
            if token not in cache:
                raise Fault('work_calendar_expired', 409)
            view = cache[token][1]
        else:
            if offset:
                raise Fault('work_calendar_snapshot_required', 400)
            try:
                start, end = value('from'), value('to')
                a, b = date.fromisoformat(start), date.fromisoformat(end)
                if a.isoformat() != start or b.isoformat() != end or not 0 <= (b - a).days <= 62 or b.year == 9999:
                    raise ValueError()
            except (TypeError, ValueError):
                raise Fault('invalid_work_calendar_range', 400) from None
            view = _build(service, start, end, value('timezone', 'Asia/Shanghai'))
            token = uuid.uuid4().hex
            while len(cache) >= CACHE_SIZE:
                del cache[next(iter(cache))]
            cache[token] = (time.monotonic() + CACHE_TTL, view)
        base = {k: view[k] for k in ('as_of', 'revision', 'today', 'timezone', 'from', 'to', 'complete', 'preview_complete', 'summary', 'days')}
        base['snapshot'] = token
        key = value('key')
        if mode == 'detail':
            if key not in view['items']:
                raise Fault('not_found', 404)
            return {**base, 'item': copy.deepcopy(view['items'][key])}
        if mode == 'progress':
            day = value('day', view['today'])
            try:
                if date.fromisoformat(day).isoformat() != day:
                    raise ValueError()
            except (TypeError, ValueError):
                raise Fault('invalid_work_calendar_query', 400) from None
            rows = []
            from .service import zone
            for source in view['items'].values():
                if source['type'] != 'project':
                    continue
                row = dict(source)
                if row.get('created') and _day(row['created'], zone(view['timezone'])) > day:
                    continue
                if day != view['today']:
                    recorded = [c for c in row.get('status_history', [])
                                if _day(c['time'], zone(view['timezone'])) <= day]
                    row['status'] = recorded[-1]['to'] if recorded and day < view['today'] else 'unrecorded'
                    row['current_state'] = False
                rows.append(row)
        elif mode == 'calendar':
            rows = view['calendar']
        elif mode == 'occurrences':
            if key not in view['occurrences']:
                raise Fault('not_found', 404)
            rows = view['occurrences'][key]
        else:
            if mode == 'children' and key not in view['items']:
                raise Fault('not_found', 404)
            keys = (view['roots'] if mode == 'roots' else view['children'].get(key, []) if mode == 'children'
                    else view['focus'].get(value('focus', 'mine'), []))
            rows = [view['items'][k] for k in keys]
        category, status = value('type', 'all'), value('status', 'all')
        if category not in ('all', 'project', 'routine', 'work', 'event'):
            raise Fault('invalid_work_calendar_query', 400)
        def matches(row):
            kind = 'routine' if row['type'] in ('run', 'preview', 'group') else 'work' if row['type'] == 'continuation' else row['type']
            category_ok = category == 'all' or kind == category
            statuses = set(row.get('states', {})) | {row['status']}
            return category_ok and (status == 'all' or status in statuses)
        if mode == 'roots' and category != 'all':
            rows = [r for r in view['items'].values() if r['type'] == category]
        def tree_matches(row, seen):
            if row['key'] in seen:
                return False
            seen.add(row['key'])
            return matches(row) or any(tree_matches(view['items'][child], seen)
                                      for child in view['children'].get(row['key'], []))
        rows = [r for r in rows if tree_matches(r, set())] if mode == 'roots' else [r for r in rows if matches(r)]
        # Locate a real occurrence by stable identity, even beyond its first page.
        locate = value('locate')
        if locate:
            index = next((i for i, row in enumerate(rows) if row['key'] == locate), None)
            if index is None:
                raise Fault('not_found', 404)
            offset = index // limit * limit
        return {**base, 'items': copy.deepcopy(rows[offset:offset + limit]), 'total': len(rows),
                'offset': offset,
                'next_offset': offset + limit if offset + limit < len(rows) else None}
