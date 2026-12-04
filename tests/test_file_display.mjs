import assert from 'node:assert/strict';
import {test} from 'node:test';
import {shortVersion, checkpointSummary, fileType} from '../web-src/fileDisplay.ts';

test('collapsed version exposes a version token, never launcher URLs or flags', () => {
  assert.equal(shortVersion('proxy https://example.test --model=opus Claude Code 2.1.310 --unsafe'), '2.1.310');
  assert.equal(shortVersion('https://example.test --flags'), '');
  assert.equal(shortVersion('v0.9.1'), '0.9.1');
});
test('checkpoint preview is one bounded human-readable summary', () => {
  assert.equal(checkpointSummary({summary: 'First\nsecond', completed: ['detail']}), 'First second');
  assert.equal(checkpointSummary({summary: 'x'.repeat(500)}).length, 140);
  assert.equal(checkpointSummary(undefined), '');
});
test('file chips label file types without paths', () => {
  assert.equal(fileType({path: 'C:\\work\\picture.PNG'}), 'PNG');
  assert.equal(fileType({name: 'report.pdf', path: '/upload/blob'}), 'PDF');
});
