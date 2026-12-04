import test from 'node:test';
import assert from 'node:assert/strict';
import {
  fetchPublicCalendar,
  mapPublicCalendarEvent,
  reconcilePublicCalendar,
} from '../../src/js/services/calendar-sync.js';

const event = {
  id: 'occurrence:1',
  title: 'Community meetup',
  start: '2026-11-13T23:30:00Z',
  end: '2026-11-14T00:30:00Z',
  timeZone: 'Asia/Kolkata',
  category: 'luma',
  url: 'https://lu.ma/example',
};

test('public mapping preserves source timezone and never infers RSVP or copies private fields', () => {
  const mapped = mapPublicCalendarEvent({ ...event, notes: 'private', ticket: 'secret' });
  assert.equal(mapped.dateKey, '2026-11-14');
  assert.equal(mapped.lumaStatus, '');
  assert.equal(mapped.lumaUrl, event.url);
  assert.equal(mapped.notes, undefined);
  assert.equal(mapped.ticket, undefined);
  assert.equal(mapped.isSynced, true);
  assert.equal(mapPublicCalendarEvent({ ...event, url: 'javascript:alert(1)' }).url, '');
});

test('all-day dates stay on the provider date even in negative-offset timezones', () => {
  const mapped = mapPublicCalendarEvent({
    ...event,
    start: '2026-11-13',
    allDay: true,
    timeZone: 'America/Los_Angeles',
  });
  assert.equal(mapped.dateKey, '2026-11-13');
  assert.equal(mapped.time, 'All Day');
});

test('unknown provider zones fall back to UTC per event during refresh', () => {
  const unknown = { ...event, id: 'unknown', timeZone: 'Provider/Unknown' };
  const [timed, allDay, valid] = reconcilePublicCalendar([], {
    configured: true,
    events: [
      { ...unknown, start: '2026-11-14T00:30:00+01:00' },
      { ...unknown, id: 'all-day', start: '2026-11-14T00:00:00+09:00', allDay: true },
      event,
    ],
  });
  assert.equal(timed.timeZone, 'UTC');
  assert.equal(timed.dateKey, '2026-11-13');
  assert.match(timed.time, /11:30\sPM UTC/);
  assert.equal(allDay.timeZone, 'UTC');
  assert.equal(allDay.dateKey, '2026-11-14');
  assert.equal(allDay.time, 'All Day');
  assert.equal(valid.timeZone, event.timeZone);
  assert.equal(valid.dateKey, '2026-11-14');
});

test('unknown zones map identically to explicit UTC across day boundaries', () => {
  for (let offset = -12; offset <= 14; offset++) {
    const sign = offset < 0 ? '-' : '+';
    const hours = String(Math.abs(offset)).padStart(2, '0');
    for (const clock of ['00:01', '23:59']) {
      for (const allDay of [false, true]) {
        const start = `2024-02-29T${clock}:00${sign}${hours}:00`;
        const entry = { ...event, start, allDay };
        const expected = mapPublicCalendarEvent({ ...entry, timeZone: 'UTC' });
        const actual = mapPublicCalendarEvent({ ...entry, timeZone: `Unknown/Zone${hours}` });
        assert.deepEqual(actual, expected);
        assert.equal(
          actual.dateKey,
          allDay ? start.slice(0, 10) : new Date(start).toISOString().slice(0, 10)
        );
      }
    }
  }
});

test('successful reconciliation replaces snapshots and live records while keeping local work', () => {
  const local = { id: 'local', isCustomUserReminder: true };
  const changelog = { id: 'release', isChangelog: true };
  const current = [{ id: 'old', isSynced: true }, local, changelog];
  const first = reconcilePublicCalendar(current, { configured: true, events: [event] });
  assert.equal(first.length, 3);
  assert.ok(!first.some(item => item.id === 'old'));
  const moved = reconcilePublicCalendar(first, {
    configured: true,
    events: [{ ...event, start: '2026-11-20T23:30:00Z' }],
  });
  assert.equal(moved.filter(item => item.isSynced).length, 1);
  assert.equal(moved.find(item => item.isSynced).dateKey, '2026-11-21');
  assert.deepEqual(reconcilePublicCalendar(moved, { configured: true, events: [] }), [
    local,
    changelog,
  ]);
});

test('unconfigured or malformed snapshots do not destroy the previous data', () => {
  const previous = [{ id: 'saved', isSynced: true }];
  assert.equal(reconcilePublicCalendar(previous, { configured: false }), previous);
  assert.throws(() => reconcilePublicCalendar(previous, { configured: true }));
  assert.throws(() => reconcilePublicCalendar(previous, { configured: true, events: [event, {}] }));
  assert.deepEqual(previous, [{ id: 'saved', isSynced: true }]);
});

test('public requests omit owner credentials and surface failed refreshes', async () => {
  let options;
  const snapshot = { configured: true, events: [] };
  assert.equal(
    await fetchPublicCalendar(async (_url, init) => {
      options = init;
      return { ok: true, json: async () => snapshot };
    }),
    snapshot
  );
  assert.equal(options.credentials, 'omit');
  assert.equal(options.cache, 'no-store');
  await assert.rejects(fetchPublicCalendar(async () => ({ ok: false })));
});
