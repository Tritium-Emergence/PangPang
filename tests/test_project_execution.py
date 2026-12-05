import copy
import concurrent.futures
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from test_bot_runtime import config
from pangpang.service import Service
from pangpang.runtime import Runtime
from pangpang.store import Fault, launch_contract, digest, verify_launch_contract
from pangpang import project_execution as pe, usage, knowledge, experience, runner


class ProjectExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = Service(config(self.root), self.root / 'data')

    def tearDown(self):
        self.app.store.close()
        self.tmp.cleanup()

    def project(self, execution=None, members=None):
        return self.app.create_project('bot-main', {'title': 'Delivery', 'execution': execution or {},
            'member_bot_ids': members or ['bot-main'], 'lead_bot_id': 'bot-main'})

    def start(self, project, key='start'):
        sent = self.app.send_project(project['id'], {'text': 'Deliver the goal'}, key)
        work = self.app.store.get('work', sent['work_id'])
        turn = self.app.store.get('turn', sent['turn_id'])
        return work, turn, turn['accounted_root_request_id']

    def test_project_budget_survives_roots_and_policy_is_frozen(self):
        project = self.project({'budget': {'time_limit_s': 60, 'token_limit': 50}})
        work, turn, root_id = self.start(project)
        first = pe.policy(self.app, work, root_id)
        call = usage.begin_call(self.app, turn, {})
        usage.finish_call(self.app, call, {'input': 50, 'output': 0})
        project = self.app.store.get('project', project['id'])
        project['execution']['template_id'] = 'T4'
        self.app.store.put('project', project)
        second_root = self.app._new_root('user', work['id'])['id']
        second = pe.policy(self.app, work, second_root, freeze=True)
        self.assertEqual(second['deadline_at'], first['deadline_at'])
        self.assertEqual(pe.denied(self.app, second), 'project_token_budget')
        self.assertEqual(pe.policy(self.app, work, root_id)['template_id'], 'T1')
        self.assertEqual(second['template_id'], 'T4')

    def test_role_preference_cannot_relax_hard_authority(self):
        project = self.project({'owner_installation_id': 'codex-local'})
        work, _, root_id = self.start(project)
        work['required_installation_id'] = 'not-this-installation'
        self.app.store.put('work', work)
        self.app.probe('codex-local')
        prepared, _ = pe.task_body(self.app, 'bot-main', work, {'prompt': 'go'}, root_id)
        routed, authority = self.app._work_for_route(work, root_id)
        result = self.app.route('bot-main', routed, prepared)
        self.assertIsNone(result['selected'])
        self.assertEqual(result['rejected'][0]['reason'], 'user_executor_constraint')
        self.assertEqual(authority['required_installation_id'], 'not-this-installation')

    def test_configured_room_delegation_uses_existing_child_and_budget(self):
        member = self.app.create_bot({'name': 'Reviewer', 'role': 'review'})['id']
        project = self.project({'template_id': 'T3', 'collaborators': [{'role': 'review', 'bot_id': member}],
                                'budget': {'max_branches': 1}}, ['bot-main', member])
        work, turn, root_id = self.start(project)
        self.assertIn('delegate', [t['function']['name'] for t in Runtime(self.app).tools_for(turn)])
        body = {'target_bot_id': member, 'goal': 'review', 'request': 'review the artifact', 'acceptance': ['findings']}
        delegated = self.app.delegate('bot-main', work['id'], body, root_request_id=root_id)
        child = self.app.store.get('work', delegated['work_id'])
        self.assertEqual(child['project_id'], project['id'])
        self.assertEqual(pe.policy(self.app, child, root_id), pe.policy(self.app, work, root_id))
        self.app.cancel_work(child['id'])
        with self.assertRaisesRegex(Fault, 'project_branch_limit'):
            self.app.delegate('bot-main', work['id'], body, root_request_id=root_id)

    def test_deadline_cancels_through_existing_chain_and_blocks_new_calls(self):
        project = self.project({'budget': {'time_limit_s': 1}})
        work, turn, root_id = self.start(project)
        root = self.app.store.get('root_request', root_id)
        self.assertEqual(self.app.next_execution_deadline(time.time()),
                         root['execution_policy']['deadline_at'])
        root['execution_policy']['deadline_at'] = time.time() - 1
        self.app.store.put('root_request', root)
        with self.assertRaisesRegex(Fault, 'project_deadline_exceeded'):
            pe.turn_budget(self.app, turn)
        self.assertTrue(pe.expire(self.app))
        self.assertEqual(self.app.store.get('turn', turn['id'])['status'], 'cancelled')
        self.assertFalse(pe.expire(self.app))

    def test_branch_limit_is_shared_across_roots_and_concurrent_admission(self):
        project = self.project({'budget': {'max_branches': 1}})
        work, _, first_root = self.start(project)
        second_root = self.app._new_root('user', work['id'])['id']
        policies = [(root, pe.policy(self.app, work, root, freeze=True))
                    for root in (first_root, second_root)]
        def admit(item):
            try:
                pe.charge_branch(self.app, *item)
                return 'admitted'
            except Fault as error:
                return error.code
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(admit, policies))
        self.assertCountEqual(results, ['admitted', 'project_branch_limit'])
        self.assertEqual(self.app.store.get('project', project['id'])['execution_branch_count'], 1)

    def test_unknown_tasks_keep_project_parallel_slot(self):
        settings = dict(pe.default(), budget_scope='project:p')
        settings['budget']['max_parallel_tasks'] = 1
        task = {'execution_policy': settings}
        self.assertFalse(pe.capacity(self.app, task, [{'status': 'unknown', 'execution_policy': settings}]))
        self.assertTrue(pe.capacity(self.app, task, []))

    def test_invalid_config_is_structured_fault(self):
        for bad in ({'template_id': []}, {'lean_enabled': 1}, {'budget': {'token_limit': True}},
                    {'collaborators': [{'role': [], 'bot_id': 'bot-main'}]}):
            with self.assertRaises(Fault):
                self.project(bad)

    def test_knowledge_binding_frozen_and_revocation_blocks_start(self):
        self.app.configure_installation('codex-local', {'knowledge_bindings': [
            {'url': 'https://kb.example/mcp', 'bearer_token_env': 'KB_TOKEN'}]})
        connection = knowledge.save(self.app, {'title': 'Docs', 'url': 'https://kb.example/mcp',
            'installation_ids': ['codex-local'], 'bot_ids': ['bot-main'], 'bearer_token_env': 'KB_TOKEN'})
        settings = dict(pe.default(), knowledge_connection_ids=[connection['id']])
        bound = knowledge.selected(self.app, settings, 'bot-main', 'codex-local')
        task = {'owner_bot_id': 'bot-main', 'installation_id': 'codex-local', 'knowledge_connections': bound}
        self.assertIsNone(knowledge.task_denied(self.app, task))
        new_body = {k: connection[k] for k in ('title', 'url', 'installation_ids', 'bot_ids', 'bearer_token_env', 'revision')}
        knowledge.save(self.app, dict(new_body, enabled=False), connection['id'])
        self.assertEqual(knowledge.task_denied(self.app, task), 'knowledge_connection_not_authorized')
        self.assertEqual(bound[0]['url'], 'https://kb.example/mcp')
        for url in ('https://user:secret@kb.example/mcp', 'https://kb.example/mcp?token=secret', 'http://public.example/mcp'):
            with self.assertRaises(Fault):
                knowledge.save(self.app, {'title': 'Bad', 'url': url, 'installation_ids': ['codex-local']})

    def test_unapproved_endpoint_cannot_receive_an_installation_secret(self):
        with self.assertRaisesRegex(Fault, 'knowledge_binding_not_approved'):
            knowledge.save(self.app, {'title': 'Wrong', 'url': 'https://unapproved.example/mcp',
                'installation_ids': ['codex-local'], 'bearer_token_env': 'OPENAI_API_KEY'})
        task = {'installation_id': 'codex-local', 'execution_id': 'never-run', 'spec_digest': 'x',
                'prompt': 'x', 'inputs': [], 'knowledge_connections': [
                    {'id': 'bad', 'url': 'https://unapproved.example/mcp', 'bearer_token_env': 'OPENAI_API_KEY'}]}
        with self.assertRaisesRegex(Fault, 'knowledge_binding_not_approved'):
            self.app.execution.spec(task)

    def test_orphan_model_measurement_closes_as_unknown_without_downtime(self):
        project = self.project()
        _, turn, _ = self.start(project)
        event_id = usage.begin_call(self.app, turn, {})
        self.app.store.close()
        self.app = Service(config(self.root), self.root / 'data')
        self.app.recover()
        totals = usage.totals(self.app, 'project:' + project['id'])
        self.assertEqual((totals['unknown_events'], totals['in_flight'], totals['active_seconds']), (1, 0, 0))
        self.assertEqual(self.app.store.get('usage_event', event_id)['status'], 'unconfirmed')
        current = usage.begin_call(self.app, turn, {})
        self.app.recover()
        self.assertEqual(self.app.store.get('usage_event', current)['status'], 'pending')
        usage.finish_call(self.app, current, {'input': 12, 'output': 3})
        totals = usage.totals(self.app, 'project:' + project['id'])
        self.assertEqual((totals['events'], totals['known_tokens'], totals['unknown_events'], totals['in_flight']),
                         (2, 15, 1, 0))

    def test_v5_contract_binds_new_options_and_old_tasks_remain_v3(self):
        task = {'execution_id': 'exec-a', 'installation_id': 'codex-local', 'prompt': 'x',
                'outputs': [], 'inputs': [], 'supervision_floor': runner.PGROUP_COOPERATIVE}
        self.assertEqual(launch_contract(task)['contract_version'], 3)
        task.update(deadline_at=time.time() + 60, knowledge_connections=[], lean_enabled=True, required_outputs=[])
        contract = launch_contract(task)
        payload = dict(task, contract=contract, contract_digest=digest(contract), min_contract_version=5)
        self.assertIsNone(verify_launch_contract(payload))
        self.assertEqual(verify_launch_contract(payload, device_contract_version=4), 'local_contract_version_unsupported')
        tampered = dict(payload, lean_enabled=False)
        self.assertEqual(verify_launch_contract(tampered), 'local_contract_payload_mismatch')
        dropped = copy.deepcopy(payload)
        del dropped['contract']['deadline_at']
        dropped['contract_digest'] = digest(dropped['contract'])
        self.assertEqual(verify_launch_contract(dropped), 'local_contract_schema_invalid')

    def test_delivery_and_all_terminal_outcomes_are_recorded_once(self):
        project = self.project()
        work, turn, _ = self.start(project)
        self.app.finish_turn(turn, 'Delivered the first reply')
        sent = self.app.send_project(project['id'], {'text': 'Next reply'}, 'next')
        self.app.finish_turn(self.app.store.get('turn', sent['turn_id']), 'Delivered the second reply')
        for state in ('succeeded', 'failed', 'cancelled', 'unknown'):
            task = {'id': state, 'execution_id': state, 'work_id': work['id'], 'owner_bot_id': 'bot-main',
                    'status': state, 'user_prompt': 'goal', 'receipt': {'status': state, 'tail': 'original raw'}}
            experience.task(self.app, task)
            experience.task(self.app, task)
        rows = experience.search(self.app, 'bot-main', work)
        self.assertEqual(rows['matching_count'], 5)
        self.assertNotIn('original raw', str([r for r in rows['items'] if r['status'] in ('failed', 'cancelled')]))
        other = dict(work, project_id='elsewhere')
        self.assertEqual(experience.search(self.app, 'bot-main', other)['matching_count'], 0)

    def test_experience_follows_real_link_field_and_matches_overlapping_chinese(self):
        project = self.project()
        work, _, _ = self.start(project)
        old = self.app.store.put('work', {'id': 'old-provisional', 'owner_bot_id': 'bot-main',
            'status': 'active', 'goal': '数据库死锁导致超时'})
        experience.task(self.app, {'id':'task-old', 'execution_id':'exec-old', 'work_id':old['id'],
            'owner_bot_id':'bot-main', 'status':'succeeded', 'user_prompt':'数据库死锁导致超时'})
        old.update(status='linked', related_work_id=work['id'])
        self.app.store.put('work', old)
        for query in ('查死锁', '锁'):
            self.assertEqual(experience.search(self.app, 'bot-main', work, query)['matching_count'], 1)
        self.assertEqual(experience.search(self.app, 'bot-main', work, '不存在')['matching_count'], 0)
        self.assertEqual(len(experience.list_scope(self.app, 'project_id', project['id'])), 1)

    def test_experience_view_scopes_reads_and_keeps_corrected_in_delivery(self):
        project = self.project()
        work, _, _ = self.start(project)
        old = self.app.store.put('work', {'id': 'unrelated', 'owner_bot_id': 'bot-main',
            'project_id': 'other', 'status': 'active'})
        with self.app.store.atomic():
            for index in range(1200):
                experience.task(self.app, {'id': str(index), 'execution_id': 'unrelated-' + str(index),
                    'work_id': old['id'], 'owner_bot_id': 'bot-main', 'status': 'succeeded'})
        message = self.app.store.put('message', {'id': 'moved-delivery', 'work_id': old['id'],
            'bot_id': 'bot-main', 'content': 'Corrected into this project'})
        kept = experience.delivery(self.app, message)
        self.app.store.put('routing_correction', {'id': 'correction-in',
            'target_message_id': message['id'], 'new_work_id': work['id']})
        with patch.object(self.app, '_all', wraps=self.app._all) as reads, \
             patch.object(experience, 'current_work', wraps=experience.current_work) as resolved:
            rows = experience.list_scope(self.app, 'project_id', project['id'])
        self.assertEqual([row['id'] for row in rows], [kept['id']])
        self.assertEqual(resolved.call_count, 1)
        self.assertTrue(all(call.kwargs.get('work_id') == work['id']
            for call in reads.call_args_list if call.args[0] == 'experience'))
        self.assertEqual(experience.list_scope(self.app, 'work_id', work['id'])[0]['work_id'], work['id'])
        target = work
        for index in range(7):
            target = self.app.store.put('work', {'id': 'linked-' + str(index), 'status': 'linked',
                'owner_bot_id': 'bot-main', 'related_work_id': target['id']})
        self.app.store.put('routing_correction', {'id': 'correction-in',
            'target_message_id': message['id'], 'new_work_id': target['id']})
        self.assertEqual([row['id'] for row in experience.list_scope(self.app, 'project_id', project['id'])],
                         [kept['id']])
        self.app.store.put('routing_correction', {'id': 'supersede',
            'target_message_id': 'other-message', 'new_work_id': work['id'],
            'superseded_message_ids': [message['id']]})
        self.assertEqual(experience.list_scope(self.app, 'work_id', work['id']), [])


class NativeUsageTests(unittest.TestCase):
    def test_codex_cumulative_replay_and_foreign_events(self):
        state = {'thread_id': 'th', 'turn_id': 'tu'}
        def event(n, thread='th', turn='tu'):
            return {'method': 'thread/tokenUsage/updated', 'params': {'threadId': thread, 'turnId': turn,
                'tokenUsage': {'total': {'totalTokens': n, 'inputTokens': n - 2, 'outputTokens': 2}}}}
        for item in (event(10), event(15), event(15), event(10), event(900, 'foreign'), event(900, turn='stale')):
            runner.apply_codex_event(state, item)
        self.assertEqual(runner.usage_receipt(state, finalized=True)['usage']['totalTokens'], 15)
        self.assertEqual(runner.usage_receipt(state, finalized=False)['usage_coverage'], 'partial')

    def test_claude_snapshot_is_not_added_to_replay_or_subagent_model_usage(self):
        state = {}
        item = {'type': 'result', 'session_id': 's', 'subtype': 'success',
                'usage': {'input_tokens': 10, 'output_tokens': 5}, 'modelUsage': {'real-model': {'inputTokens': 10}}}
        runner.apply_stream_event(state, item)
        runner.apply_stream_event(state, item)
        raw = runner.usage_receipt(state, finalized=True)
        self.assertEqual(usage.normalize(raw['usage'], raw['usage_dialect'])['total_tokens'], 15)
        self.assertEqual(raw['usage_models'], ['real-model'])

    def test_opencode_real_step_deltas_and_explicit_text_mode(self):
        state = {}
        for key in ('a', 'a', 'b'):
            runner.apply_opencode_usage(state, {'type': 'step_finish', 'part': {'id': key, 'sessionID': 's', 'tokens': {'total': 10}}})
        self.assertEqual(state['usage']['total_tokens'], 20)
        for argv in (['opencode', '--', 'run'], ['opencode', 'run', '--format', 'default'], ['opencode', '--title', 'run']):
            self.assertEqual(runner.opencode_usage_argv(argv), (argv, None))
        self.assertEqual(runner.opencode_usage_argv(['gemini-opencode', 'run'])[1], 'opencode-json')

    def test_mcp_native_configuration_has_no_token_and_preserves_sandbox(self):
        spec = {'argv': ['codex', 'exec', '--sandbox', 'read-only', '-'], 'stdin_protocol': runner.CODEX_APP_SERVER,
                'knowledge_connections': [{'id': 'docs', 'url': 'https://kb.example/mcp', 'bearer_token_env': 'KB_TOKEN'}]}
        argv = runner.executor_argv(spec, 'prompt')
        self.assertIn('app-server', argv)
        self.assertTrue(any('bearer_token_env_var="KB_TOKEN"' in part for part in argv))
        self.assertTrue(any('required=true' in part for part in argv))
        spec['knowledge_connections'][0]['url'] = 'https://kb.example/brain-🧠/mcp'
        unicode_argv = runner.executor_argv(spec, 'prompt')
        config_line = next(part for part in unicode_argv if '.url=' in part)
        parsed = tomllib.loads(config_line)
        self.assertEqual(next(iter(parsed['mcp_servers'].values()))['url'],
                         spec['knowledge_connections'][0]['url'])
        with self.assertRaisesRegex(ValueError, 'project_deadline_exceeded'):
            runner.executor_argv(dict(spec, deadline_at=1), 'prompt')


class ProjectConnectorContractTests(unittest.TestCase):
    def test_broker_normalizes_v5_defaults_before_device_verification(self):
        from test_connector import ConnectorTests
        for options in ({'budget': {'time_limit_s': 60}}, {'lean_enabled': True}):
            with self.subTest(options=options):
                fixture = ConnectorTests()
                fixture.setUp()
                try:
                    app = fixture.app
                    project = app.create_project('bot-main', {'title':'v5 boundary', 'execution':options})
                    sent = app.send_project(project['id'], {'text':'run fixture'}, 'v5')
                    app.submit_task('bot-main', sent['work_id'], {'prompt':'never actually launch'})
                    app.task_step()
                    payload = app.store.find('command', action='start')[0]['payload']
                    self.assertEqual(payload['min_contract_version'], 5)
                    self.assertEqual(payload['knowledge_connections'], [])
                    self.assertEqual(payload['required_outputs'], [])
                    self.assertIsNone(verify_launch_contract(payload))
                    with patch.object(fixture.connector.execution, 'start', return_value={'pid':0}) as launch:
                        self.assertTrue(fixture.connector.start(payload)['accepted'])
                        launch.assert_called_once()
                    tampered = copy.deepcopy(payload)
                    del tampered['knowledge_connections']
                    self.assertEqual(verify_launch_contract(tampered), 'local_contract_payload_mismatch')
                finally:
                    fixture.tearDown()


if __name__ == '__main__':
    unittest.main()
