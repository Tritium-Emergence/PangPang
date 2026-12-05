import time
import threading
import unittest
from datetime import datetime
from unittest.mock import patch
import test_calendar_events as fixtures
from pangpang.work_calendar import query
from pangpang.store import Fault
from pangpang.http import serve


class WorkCalendarTests(fixtures.CalendarFixture):
    def read(self, **kwargs):
        return query(self.app, {k: [str(v)] for k, v in {'from': '2026-12-01', 'to': '2026-12-31', **kwargs}.items()})

    def test_failed_unread_coalesced_and_paged_occurrences_read_without_mutation(self):
        routine = self.app.create_routine('bot-main', {'instruction': 'Research', 'schedule': {'type':'interval','minutes':65}})
        self.app.pause_routine('bot-main', routine['id'])
        stamp = datetime.fromisoformat('2026-12-05T12:00:00+08:00').timestamp()
        for i in range(23):
            wid = 'w'+str(i) if i == 0 else None
            if wid:
                self.app.store.put('work', {'id':wid,'owner_bot_id':'bot-main','status':'failed','routine_id':routine['id'], 'goal':'Failure', 'created':stamp})
                self.app.store.put('notification', {'id':'unread','work_id':wid,'kind':'result','read':False})
            self.app.store.put('routine_run', {'id':'run'+str(i),'routine_id':routine['id'],'scheduled_for':stamp+i,
                'work_id':wid,'outcome':'coalesced' if i else None})
        before = self.app.store.event_bounds()
        view = self.read()
        self.assertEqual(before, self.app.store.event_bounds())
        group = next(r for r in view['items'] if r['type']=='group')
        self.assertEqual((group['slot_count'],group['started_work_count'],group['coalesced_count']), (23,1,22))
        rows, offset = [], 0
        while offset is not None:
            page = self.read(mode='occurrences', snapshot=view['snapshot'], key=group['key'], offset=offset, limit=7)
            rows += page['items']; offset = page['next_offset']
        self.assertEqual(len({r['key'] for r in rows}),23)
        detail=self.read(mode='detail', snapshot=view['snapshot'], key='work:w0')['item']
        self.assertEqual(detail['status'],'failed')
        self.assertTrue(detail['unread'])
        self.assertEqual(detail['scheduled_for'], stamp)
        self.assertEqual(detail['date_basis'], 'scheduled')
        self.assertNotIn('delivered',group['states'])

    def test_metadata_preserves_approval_anchor_and_preview_identity(self):
        r=self.app.create_routine('bot-main',{'instruction':'run','schedule':{'type':'interval','minutes':65}})
        before={k:r.get(k) for k in ('active','next_run_at','approval_state','approved_digest','schedule_version','schedule_anchor')}
        r=self.app.routine_metadata(r['id'],{'revision':r['revision'],'title':'Short'})
        self.assertEqual({k:r.get(k) for k in before},before)
        with self.assertRaises(Fault):
            self.app.routine_metadata(r['id'],{'revision':r['revision'],'active':False})
        r=self.app.update_routine('bot-main',r['id'],{'revision':r['revision'],'instruction':'new'},require_approval=True)
        self.assertEqual(r['approval_state'],'pending');self.assertFalse(r['active'])
        self.assertIsNone(r['next_run_at'])

    def test_roots_over_1000_including_unplanned_and_consistent_paging(self):
        with self.app.store.atomic():
            for i in range(1003):
                self.app.store.put('project', {'id':'p%04d'%i,'title':'P'+str(i)})
        first=self.read(mode='roots',limit=500)
        self.app.store.put('project', {'id':'new','title':'later'})
        second=self.read(mode='roots',snapshot=first['snapshot'],limit=500,offset=500)
        third=self.read(mode='roots',snapshot=first['snapshot'],limit=500,offset=1000)
        self.assertEqual(first['as_of'],third['as_of'])
        self.assertEqual(len(first['items']+second['items']+third['items']),1003)
        self.assertEqual(self.read(mode='roots')['total'],1004)
        with self.assertRaises(Fault) as caught:
            self.read(snapshot='expired')
        self.assertEqual(caught.exception.code,'work_calendar_expired')

    def test_chat_work_trees_never_enter_calendar_scope(self):
        stamp = datetime.fromisoformat('2026-12-05T08:00:00+08:00').timestamp()
        self.app.store.put('project', {'id': 'scope-project', 'title': 'Scope'})
        r = self.app.create_routine('bot-main', {'instruction': 'cycle', 'schedule': {'type': 'interval', 'minutes': 65}})
        for wid, parent, extra in [
            ('chat', None, {'kind': 'conversation'}),
            ('chat-child', 'chat', {'kind': 'delegated'}),
            ('legacy', None, {}),
            ('proj-work', None, {'kind': 'conversation', 'project_id': 'scope-project'}),
            ('proj-child', 'proj-work', {'kind': 'delegated'}),
            ('routine-work', None, {'kind': 'routine', 'routine_id': r['id'], 'scheduled_for': stamp}),
        ]:
            self.app.store.put('work', {'id': wid, 'owner_bot_id': 'bot-main', 'status': 'active',
                                        'parent_work_id': parent, 'created': stamp, **extra})
        self.app.store.put('task', {'id': 'chat-task', 'work_id': 'chat', 'status': 'awaiting_approval'})
        self.app.store.put('notification', {'id': 'chat-note', 'work_id': 'chat', 'kind': 'result', 'read': False})
        self.app.store.put('task', {'id': 'proj-task', 'work_id': 'proj-work', 'status': 'awaiting_approval'})
        excluded = {'work:chat', 'work:chat-child', 'work:legacy'}
        view = self.read()
        self.assertTrue(excluded.isdisjoint({row.get('detail_key') for row in view['items']}))
        works = self.read(snapshot=view['snapshot'], mode='roots', type='work', limit=500)
        listed = {row['key'] for row in works['items']}
        self.assertTrue(excluded.isdisjoint(listed))
        self.assertIn('work:proj-work', listed)
        self.assertIn('work:proj-child', listed)
        self.assertIn('work:routine-work', listed)
        mine = self.read(snapshot=view['snapshot'], mode='focus', focus='mine')
        self.assertTrue(excluded.isdisjoint({row['key'] for row in mine['items']}))
        self.assertEqual(mine['summary']['mine']['work_count'], 1)
        unread = self.read(snapshot=view['snapshot'], mode='focus', focus='unread')
        self.assertTrue(excluded.isdisjoint({row['key'] for row in unread['items']}))
        children = self.read(snapshot=view['snapshot'], mode='children', key='work:proj-work')
        self.assertEqual([row['key'] for row in children['items']], ['work:proj-child'])
        self.assertEqual(children['items'][0]['root_work_id'], 'proj-work')
        with self.assertRaises(Fault) as caught:
            self.read(snapshot=view['snapshot'], mode='detail', key='work:chat')
        self.assertEqual(caught.exception.status, 404)

    def test_root_counts_not_tasks_or_children_and_history_is_explicit(self):
        self.app.store.put('project', {'id': 'scope', 'title': 'Scope'})
        for wid, parent, project in [('parent', None, 'scope'), ('a', 'parent', None), ('b', 'parent', None)]:
            self.app.store.put('work', {'id': wid, 'owner_bot_id': 'bot-main', 'status': 'active',
                                        'parent_work_id': parent, 'project_id': project})
        for wid in ['a','b']:
            self.app.store.put('task',{'id':'t'+wid,'work_id':wid,'status':'awaiting_approval'})
        view=self.read(mode='focus',focus='mine')
        self.assertEqual(view['summary']['mine']['work_count'],1)
        self.assertEqual(len(view['items']),2)

    def test_previews_are_stable_across_ranges_advancement_and_materialization(self):
        r=self.app.create_routine('bot-main',{'instruction':'interval','schedule':{'type':'interval','minutes':65}})
        anchor=datetime.fromisoformat('2026-12-01T00:00:00.123500+08:00').timestamp()
        r.update(next_run_at=anchor,schedule_anchor=anchor)
        r=self.app.store.put('routine',r)
        def occurrences(view):
            rows=[]
            for group in view['items']:
                if group['type']=='group':
                    rows+=self.read(mode='occurrences',snapshot=view['snapshot'],key=group['key'],limit=500)['items']
            return rows
        full=occurrences(self.read(limit=500))
        late=occurrences(self.read(**{'from':'2026-12-20'},limit=500))
        self.assertEqual({x['key'] for x in full if x['date']>='2026-12-20'}, {x['key'] for x in late})
        r.update(next_run_at=anchor+65*60+.001)
        self.app.store.put('routine',r)
        advanced=occurrences(self.read(limit=500))
        self.assertEqual({x['key'] for x in full[1:]},{x['key'] for x in advanced})
        self.app.store.put('routine_run',{'id':'real','routine_id':r['id'],'scheduled_for':r['next_run_at'],
            'schedule_version':r['schedule_version'],'outcome':'coalesced','reason':'scheduled'})
        actual=occurrences(self.read(limit=500))
        self.assertNotIn(advanced[0]['key'],{x['key'] for x in actual})
        self.assertIn('run:real',{x['key'] for x in actual})
        self.assertEqual(len(actual),len(advanced))

    def test_cross_midnight_continuations_and_canonical_detail_keep_one_execution(self):
        start=datetime.fromisoformat('2026-12-05T23:55:00+08:00').timestamp()
        self.app.store.put('project',{'id':'night-project','title':'Night'})
        self.app.store.put('work',{'id':'overnight','owner_bot_id':'bot-main','status':'delivered','created':start,'project_id':'night-project'})
        self.app.store.put('task',{'id':'overnight-task','work_id':'overnight','status':'succeeded','started':start,'ended':start+30*60})
        view=self.read()
        rows=[r for r in view['items'] if r.get('detail_key')=='work:overnight']
        self.assertEqual({r['date'] for r in rows},{'2026-12-05','2026-12-06'})
        self.assertEqual(sum(r['type']=='work' for r in rows),1)
        detail=self.read(mode='detail',snapshot=view['snapshot'],key='work:overnight')['item']
        self.assertEqual(detail['actual_started'],start)
        self.assertEqual(detail['last_execution_ended'],start+30*60)

    def test_grouped_history_keeps_descendants_and_latest_day_first(self):
        r=self.app.create_routine('bot-main',{'instruction':'history','schedule':{'type':'interval','minutes':65}})
        self.app.pause_routine('bot-main',r['id'])
        start=datetime.fromisoformat('2026-12-04T10:00:00+08:00').timestamp()
        for i in range(46):
            wid='h'+str(i)
            stamp=start+(i//23)*86400+(i%23)*60
            self.app.store.put('work',{'id':wid,'routine_id':r['id'],'owner_bot_id':'bot-main','status':'delivered','scheduled_for':stamp})
            self.app.store.put('routine_run',{'id':'r'+str(i),'routine_id':r['id'],'work_id':wid,'scheduled_for':stamp})
            self.app.store.put('notification',{'id':'n'+str(i),'work_id':wid,'kind':'result','read':False})
        self.app.store.put('work',{'id':'delegated','owner_bot_id':'bot-main','parent_work_id':'h45','status':'active'})
        view=self.read(mode='children',key='routine:'+r['id'])
        self.assertEqual([x['date'] for x in view['items']],['2026-12-05','2026-12-04'])
        self.assertEqual([x['child_count'] for x in view['items']],[23,23])
        first=self.read(mode='children',key=view['items'][0]['key'],snapshot=view['snapshot'])
        self.assertEqual(first['items'][0]['key'],'run:r45')
        delegated=self.read(mode='children',key='run:r45',snapshot=view['snapshot'])
        self.assertEqual([x['key'] for x in delegated['items']],['work:delegated'])
        unread=self.read(mode='focus',focus='unread',snapshot=view['snapshot'])
        self.assertEqual(len(unread['items']),2)
        self.assertEqual(unread['summary']['unread']['work_count'],46)

    def test_overnight_running_fact_survives_an_independent_approval(self):
        start=datetime.fromisoformat('2026-12-05T23:55:00+08:00').timestamp()
        self.app.store.put('project',{'id':'mixed-project','title':'Mixed'})
        self.app.store.put('work',{'id':'mixed','owner_bot_id':'bot-main','status':'active','created':start,'project_id':'mixed-project'})
        self.app.store.put('task',{'id':'running','work_id':'mixed','status':'running','started':start})
        self.app.store.put('task',{'id':'approve','work_id':'mixed','status':'awaiting_approval'})
        with patch('pangpang.work_calendar.time.time',return_value=start+1200):
            view=self.read()
        refs=[r for r in view['items'] if r.get('detail_key')=='work:mixed']
        self.assertEqual({r['date'] for r in refs},{'2026-12-05','2026-12-06'})
        self.assertEqual(next(r for r in refs if r['type']=='continuation')['status'],'attention')
        self.assertEqual(sum(r['type']=='work' for r in refs),1)

    def test_query_aggregation_does_not_hold_store_lock(self):
        import pangpang.work_calendar as calendar
        entered,release=threading.Event(),threading.Event()
        original=calendar.attention
        def paused(*args,**kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return original(*args,**kwargs)
        errors=[]
        def read():
            try:self.read()
            except Exception as error:errors.append(error)
        with patch.object(calendar,'attention',paused):
            worker=threading.Thread(target=read)
            worker.start()
            try:
                self.assertTrue(entered.wait(5))
                acquired=self.app.store.lock.acquire(timeout=1)
                self.assertTrue(acquired)
                if acquired:self.app.store.lock.release()
            finally:
                release.set();worker.join(5)
        self.assertFalse(errors)

    def test_full_history_read_allows_commit_and_keeps_one_sqlite_revision(self):
        import pangpang.work_calendar as calendar
        with self.app.store.atomic():
            for i in range(5000):
                self.app.store.put('task', {'id':'historical-%s'%i,'status':'succeeded'})
        entered,release,committed=threading.Event(),threading.Event(),threading.Event()
        original=calendar._rows
        def paused(db,kind,fields):
            if kind == 'task':
                entered.set()
                self.assertTrue(release.wait(5))
            return original(db,kind,fields)
        reads,errors=[],[]
        def read():
            try:reads.append(self.read(mode='roots'))
            except Exception as error:errors.append(error)
        def write():
            self.app.store.put('project',{'id':'concurrent','title':'Committed during history read'})
            committed.set()
        with patch.object(calendar,'_rows',paused):
            reader=threading.Thread(target=read);reader.start()
            writer=None
            try:
                self.assertTrue(entered.wait(5))
                writer=threading.Thread(target=write);writer.start()
                self.assertTrue(committed.wait(2), 'history reads must not stall receipt commits')
            finally:
                release.set();reader.join(5)
                if writer:writer.join(5)
        self.assertFalse(errors)
        self.assertNotIn('project:concurrent',{r['key'] for r in reads[0]['items']})
        self.assertIn('project:concurrent',{r['key'] for r in self.read(mode='roots')['items']})

    def test_historical_project_status_unknown_before_first_fact_and_no_future_prediction(self):
        self.app.store.put('project',{'id':'history-project','title':'Project','status':'完成'})
        stamp=datetime.fromisoformat('2026-12-03T10:00:00+08:00').timestamp()
        self.app.store.put('project_status_change',{'id':'change','project_id':'history-project','from':'进行中','to':'暂停','time':stamp})
        self.assertEqual(self.read(mode='progress',day='2026-12-02')['items'][0]['status'],'unrecorded')
        self.assertEqual(self.read(mode='progress',day='2026-12-03')['items'][0]['status'],'暂停')
        self.assertEqual(self.read(mode='progress',day='2099-12-03')['items'][0]['status'],'unrecorded')

    def test_metadata_negative_types_and_stale_revision_do_not_mutate(self):
        r=self.app.create_routine('bot-main',{'instruction':'run','schedule':{'type':'daily','time':'09:00'}})
        for bad in ([],{},True,1,''):
            with self.subTest(project_id=bad),self.assertRaises(Fault):
                self.app.routine_metadata(r['id'],{'revision':r['revision'],'display_project_id':bad})
        self.app.routine_metadata(r['id'],{'revision':r['revision'],'title':'new'})
        with self.assertRaises(Fault):self.app.routine_metadata(r['id'],{'revision':r['revision'],'title':'stale'})
        with self.assertRaises(Fault):self.app.update_routine('bot-main',r['id'],{'revision':True,'instruction':'bad'},require_approval=True)


class WorkCalendarHttpTests(fixtures.CalendarFixture):
    def setUp(self):
        super().setUp()
        self.token = 'c' * 32
        self.server = serve(self.app, self.token, port=0)
        self.origin = 'http://127.0.0.1:%d' % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    request = fixtures.CalendarEventsHttpTests.request
    def test_operator_read_auth_and_metadata(self):
        path='work-calendar?from=2026-12-01&to=2026-12-31'
        self.assertEqual(self.request(path,auth=False)[0],401)
        self.assertEqual(self.request(path)[0],200)
        status,r=self.request('routines',{'instruction':'Later','schedule':{'type':'one-shot','at':'2099-01-01T10:00'}})
        self.assertEqual(status,200)
        self.assertEqual(self.request('routines/'+r['id']+'/metadata',{'revision':r['revision'],'title':'Test'},key='metadata')[0],200)
        self.assertEqual(len(self.app.store.find('work')),0)
        self.assertEqual(self.request('routines',{'instruction':'past','schedule':{'type':'one-shot','at':'2001-01-01T09:00'}},key='past')[0],400)


if __name__ == '__main__':
    unittest.main()
