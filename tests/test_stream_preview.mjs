// Stream preview reducer used by the live message view.
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {applyPreviewFrame, mergeRefreshScope} from '../web-src/pure.ts';

test('a suffix extends the preview and a gap or a shrink does not invent text', () => {
  let cur = applyPreviewFrame(undefined, {text: '你好', rev: 1});
  assert.deepEqual(cur, {text: '你好', rev: 1, done: false});
  cur = applyPreviewFrame(cur, {delta: '，世界', rev: 2, base_rev: 1});
  assert.equal(cur.text, '你好，世界');
  assert.equal(cur.rev, 2);
  // Stale rev is ignored.
  assert.equal(applyPreviewFrame(cur, {text: 'nope', rev: 2}), cur);
  // A suffix whose base the client does not hold is dropped.
  assert.equal(applyPreviewFrame(cur, {delta: '!', rev: 4, base_rev: 3}), cur);
  // A tool round restarts from a full frame, even when the text is shorter.
  cur = applyPreviewFrame(cur, {text: '好', rev: 5});
  assert.equal(cur.text, '好');
  cur = applyPreviewFrame(cur, {done: true});
  assert.equal(cur.done, true);
  assert.equal(cur.text, '好');
  // done with no preview does not create a phantom stream
  assert.equal(applyPreviewFrame(undefined, {done: true}), undefined);
});

test('only message.changed skips the dashboard snapshot', () => {
  assert.equal(mergeRefreshScope('messages', 'message.changed'), 'messages');
  assert.equal(mergeRefreshScope('all', 'message.changed'), 'all');
  for (const type of ['turn.changed', 'work.changed', 'reset', undefined, '']) {
    assert.equal(mergeRefreshScope('messages', type), 'all');
  }
});

import {roomPreviewSpeaker} from '../web-src/pure.ts';
import {inspectorWorkId} from '../web-src/scope.ts';

test('a preview keeps the acting bot across a suffix and never invents a lead', () => {
  let cur = applyPreviewFrame(undefined, {text: '成员', rev: 1, bot_id: 'bot-member'});
  assert.equal(cur.bot_id, 'bot-member');
  cur = applyPreviewFrame(cur, {delta: '继续', rev: 2, base_rev: 1});
  assert.equal(cur.bot_id, 'bot-member');
  assert.equal(roomPreviewSpeaker(cur.bot_id, undefined), 'bot-member');
  // No stream author and no snapshot turn: do not fall back to the lead.
  assert.equal(roomPreviewSpeaker(undefined, undefined), undefined);
  assert.equal(roomPreviewSpeaker(undefined, 'bot-member'), 'bot-member');
});

test('an unbound project has no Inspector work and cannot use a private hint', () => {
  const previous = globalThis.sessionStorage;
  const store = new Map();
  globalThis.sessionStorage = {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, value) => store.set(key, String(value)),
    removeItem: (key) => store.delete(key),
    clear: () => store.clear(),
    key: () => null,
    get length() { return store.size; },
  };
  try {
    sessionStorage.setItem('currentWorkId:bot-lead', 'work-private');
    assert.equal(
      inspectorWorkId({title: 'Room'}, null, 'bot-lead', [{from: 'user', work_id: 'work-private'}]),
      null,
    );
    assert.equal(
      inspectorWorkId({room_work_id: 'work-room'}, 'work-private', 'bot-lead', []),
      'work-room',
    );
    assert.equal(
      inspectorWorkId(null, null, 'bot-lead', []),
      'work-private',
    );
  } finally {
    globalThis.sessionStorage = previous;
  }
});

import {privateActiveTurns, privateProgressWork} from '../web-src/pure.ts';

test('private chat progress never selects a project room', () => {
  const delivered = {id: 'work-private', owner_bot_id: 'bot-lead', attention: 'settled', room: false, created: 1};
  const room = {id: 'work-room', owner_bot_id: 'bot-lead', attention: 'working', room: true, created: 3, goal: '房间目标'};
  assert.equal(privateProgressWork([delivered, room], 'bot-lead', delivered), undefined);
  const other = {id: 'work-other', owner_bot_id: 'bot-lead', attention: 'working', room: false, created: 2};
  assert.equal(privateProgressWork([delivered, room, other], 'bot-lead', delivered), other);
  const turns = [
    {id: 't-room', bot_id: 'bot-lead', work_id: 'work-room', status: 'running'},
    {id: 't-priv', bot_id: 'bot-lead', work_id: 'work-private', status: 'queued'},
  ];
  const active = privateActiveTurns(turns, [delivered, room], 'bot-lead');
  assert.deepEqual(active.map((t) => t.id), ['t-priv']);
});
