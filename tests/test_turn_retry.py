import tempfile
import unittest
from pathlib import Path

from pangpang.service import Service
from pangpang.store import Fault
from pangpang.pi_runtime import _model_fault
from pangpang.runtime import Runtime
from test_bot_runtime import config, call


class TurnRetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.app = Service(config(root), root / 'data')
        self.store = self.app.store
        sent = self.app.send('bot-main', {'text': 'hello'}, 'initial')
        self.turn = self.store.get('turn', sent['turn_id'])
        self.turn.update(status='blocked', error='model_auth_failed', retry_count=3)
        self.turn = self.store.put('turn', self.turn)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def retry(self, turn=None):
        turn = turn or self.turn
        return self.app.retry_turn(turn['id'], {'confirmed': True, 'revision': turn['revision']})

    def rejected(self, expected=None):
        before = self.store.get('turn', self.turn['id'])
        view = self.app.turn_retry_status(before['id'])
        self.assertFalse(view['eligible'])
        if expected:
            self.assertEqual(view['reason'], expected)
        with self.assertRaises(Fault) as raised:
            self.retry(before)
        self.assertEqual(raised.exception.code, view['reason'])
        self.assertEqual(self.store.get('turn', before['id']), before)

    def test_read_only_preview_and_retry_preserve_identity_authority_and_budgets(self):
        root = self.store.get('root_request', self.turn['accounted_root_request_id'])
        work = self.store.get('work', self.turn['work_id'])
        before = self.store.event_bounds()
        preview = self.app.turn_retry_status(self.turn['id'])
        self.assertTrue(preview['eligible'])
        self.assertEqual(self.store.event_bounds(), before)
        queued = self.retry()
        self.assertEqual(queued['status'], 'queued')
        self.assertIsNone(queued['error'])
        for key in ('id', 'work_id', 'bot_id', 'accounted_root_request_id', 'trigger_root_request_id',
                    'rounds', 'retry_count', 'history'):
            self.assertEqual(queued[key], self.turn[key])
        self.assertEqual(self.store.get('root_request', root['id']), root)
        self.assertEqual(self.store.get('work', work['id']), work)
        with self.assertRaises(Fault) as raised:
            self.retry()
        self.assertEqual(raised.exception.code, 'turn_retry_stale')

    def test_confirmation_and_exact_revision_are_required(self):
        for body in ({}, {'confirmed': False, 'revision': self.turn['revision']},
                     {'confirmed': True, 'revision': True},
                     {'confirmed': True, 'revision': self.turn['revision'], 'rounds': 0}):
            with self.subTest(body=body), self.assertRaises(Fault):
                self.app.retry_turn(self.turn['id'], body)
        self.assertEqual(self.store.get('turn', self.turn['id']), self.turn)

    def test_newer_turn_even_when_done_makes_old_retry_stale(self):
        other = dict(self.turn, id='newer-turn', status='done', created=self.turn['created'] + 1)
        other.pop('revision')
        self.store.put('turn', other)
        self.rejected('turn_retry_stale')

    def test_cancel_and_hard_timeout_remain_blocked(self):
        for flag in ('cancel_requested', 'hard_timeout_requested'):
            with self.subTest(flag=flag):
                changed = dict(self.turn, **{flag: True})
                self.store.put('turn', changed)
                self.rejected('turn_retry_unsafe')
                current = self.store.get('turn', self.turn['id'])
                current.pop(flag)
                self.turn = self.store.put('turn', current)

    def test_tool_history_and_compaction_cannot_hide_side_effects(self):
        for fields in ({'history': [call('checkpoint_work')]},
                       {'history': [{'role': 'tool', 'tool_call_id': 'old-call', 'content': '{}'}]},
                       {'compactions': 1}, {'recovery_dispatched': False},
                       {'rounds': 1}, {'error': 'turn_budget', 'rounds': 8}):
            with self.subTest(fields=fields):
                current = self.store.get('turn', self.turn['id'])
                changed = dict(self.turn, revision=current['revision'], **fields)
                self.store.put('turn', changed)
                self.rejected('turn_retry_unsafe')

    def test_committed_tool_without_history_is_still_rejected(self):
        self.store.journal_once('tool:' + self.turn['id'], 'old-call', {}, {'ok': True})
        self.rejected('turn_retry_unsafe')

    def test_unknown_or_pending_execution_remains_isolated(self):
        for status in ('unknown', 'running', 'starting', 'cancel_requested', 'queued', 'awaiting_approval'):
            with self.subTest(status=status):
                task = {'id': 'execution', 'work_id': self.turn['work_id'], 'status': status}
                if self.store.find('task', limit=1):
                    task['revision'] = self.store.get('task', 'execution')['revision']
                self.store.put('task', task)
                self.rejected('turn_retry_busy')

    def test_pending_join_and_closed_work_cannot_resume(self):
        work = self.store.get('work', self.turn['work_id'])
        work['pending_dep_ids'] = ['unsettled']
        self.store.put('work', work)
        self.rejected('turn_retry_busy')
        for status in ('delivered', 'failed', 'cancelled', 'linked'):
            work = self.store.get('work', work['id'])
            work['status'] = status
            self.store.put('work', work)
            self.rejected('turn_retry_work_closed')

    def test_a_child_obligation_cannot_be_reopened(self):
        work = self.store.get('work', self.turn['work_id'])
        work['parent_work_id'] = 'parent'
        self.store.put('work', work)
        self.rejected('turn_retry_unsafe')

    def test_room_request_reports_unsupported_without_inventing_execution(self):
        work = self.store.get('work', self.turn['work_id'])
        work['room'] = True
        self.store.put('work', work)
        self.rejected('turn_retry_room_unsupported')
        current = self.store.get('turn', self.turn['id'])
        current['bot_id'] = 'room-member'
        self.store.put('turn', current)
        self.rejected('turn_retry_room_unsupported')

    def test_confirmed_retry_can_finish_after_model_is_corrected(self):
        class Model:
            def complete(self, profile, messages, tools):
                return {'content': 'ready'}, {}

        self.turn.update(finished_at=1, model_duration_ms=1, queue_wait_ms=1, run_attempt_id=2)
        self.turn = self.store.put('turn', self.turn)
        queued = self.retry()
        self.assertNotIn('finished_at', queued)
        runtime = Runtime(self.app, Model())
        self.assertTrue(runtime.scheduler.run_one_sync())
        finished = self.store.get('turn', self.turn['id'])
        self.assertEqual(finished['status'], 'done')
        self.assertEqual(finished['run_attempt_id'], 3)
        self.assertGreater(finished['finished_at'], 1)
        self.assertEqual(finished['retry_count'], 3)
        self.assertEqual(self.store.get('work', self.turn['work_id'])['status'], 'delivered')
        self.assertEqual(self.store.find('task'), [])


class TransportAuthTests(unittest.TestCase):
    def test_only_observed_auth_status_is_permanent_for_this_request(self):
        for status in (401, 403):
            fault = _model_fault({'httpStatus': status, 'errorMessage': '429 authentication gateway text'})
            self.assertEqual(fault.code, 'model_auth_failed')
            self.assertIs(fault.retryable_in_same_turn, False)
        for status in (None, '401', 200, True):
            fault = _model_fault({'httpStatus': status, 'errorMessage': 'authentication upstream unavailable'})
            self.assertIsNot(fault.retryable_in_same_turn, False)

    def test_gateway_status_wins_over_auth_words_and_rate_limits_stay_transient(self):
        for status in (429, 502, 503, 504):
            fault = _model_fault({'httpStatus': status, 'errorMessage': '401 authentication gateway unavailable'})
            self.assertEqual(fault.code, 'model_rate_limited' if status == 429 else 'model_request_failed')
            self.assertIsNot(fault.retryable_in_same_turn, False)
