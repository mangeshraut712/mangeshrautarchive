import test from 'node:test';
import assert from 'node:assert/strict';
import { calendarOccurrenceKey } from '../../src/js/utils/calendar-identity.js';
import { CalendarWidget } from '../../src/js/modules/calendar.js';

test('public Luma fallback preserves editions without unclassified provider events', () => {
  const originalDocument = globalThis.document;
  globalThis.document = { getElementById: () => null };
  try {
    const widget = new CalendarWidget('calendar-widget');
    const builders = widget.reminders.filter(r => r.text === 'Touch Grass Builders - Pune Edition');
    assert.equal(builders.length, 1);
    assert.equal(builders[0].dateKey, '2026-11-21');
    assert.equal(builders[0].lumaStatus, 'going');
    assert.equal(
      widget.reminders.filter(r => r.text === 'Build Faster with AI and APIs (Session 4)').length,
      1
    );
    assert.equal(widget.reminders.filter(r => /NEO4J/.test(r.text)).length, 1);
    assert.equal(
      widget.reminders.filter(r => r.dateKey === '2026-09-12' && /AAIF Agentic AI Day/.test(r.text))
        .length,
      0
    );
    assert.equal(
      widget.reminders.filter(r => r.text === 'Touch The Real Grass: Sinhagad Fort Trek 🚩').length,
      0
    );
    const devDays = widget.reminders.filter(r => r.text === 'Dev Days | Pune, India');
    assert.deepEqual(
      devDays.map(r => r.dateKey),
      ['2026-09-19', '2026-10-16']
    );
    assert.equal(
      widget.reminders.find(r => r.text === 'JS Pune: Women in Tech × AI').completed,
      false
    );
  } finally {
    if (originalDocument === undefined) delete globalThis.document;
    else globalThis.document = originalDocument;
  }
});

function timestampWithOffset(instant, minutes) {
  const local = new Date(instant + minutes * 60_000).toISOString().slice(0, -1);
  const magnitude = Math.abs(minutes);
  const hours = String(Math.floor(magnitude / 60)).padStart(2, '0');
  const remainder = String(magnitude % 60).padStart(2, '0');
  return `${local}${minutes < 0 ? '-' : '+'}${hours}:${remainder}`;
}

test('provider copies share one key across timestamp offsets and preserve distinct occurrences', () => {
  // 7ab5f917 replaced raw provider timestamp strings in the key with UTC instants.
  for (const start of [
    '2024-02-29T23:59:59.999Z',
    '2026-11-15T00:30:00Z',
    '2027-01-01T00:00:00Z',
  ]) {
    const from = Date.parse(start);
    const until = from + 3_600_000;
    const entry = { title: 'Sinhagad Trek 🚩', start, end: new Date(until).toISOString() };
    const key = calendarOccurrenceKey(entry);
    for (let offset = -720; offset <= 840; offset++) {
      const copy = {
        text: '  ＳＩＮＨＡＧＡＤ—Trek  ',
        startAt: timestampWithOffset(from, offset),
        endAt: timestampWithOffset(until, 120 - offset),
      };
      assert.equal(calendarOccurrenceKey(copy), key, JSON.stringify(copy));
    }
    for (const changed of [
      { title: 'Sinhagad Trek 2' },
      { start: new Date(from + 1).toISOString() },
      { end: new Date(until - 1).toISOString() },
      { allDay: true },
    ]) {
      assert.notEqual(
        calendarOccurrenceKey({ ...entry, ...changed }),
        key,
        JSON.stringify(changed)
      );
    }
  }
});

test('distinct symbol-only titles at the same time remain separate calendar occurrences', () => {
  const when = { start: '2026-11-15T00:30:00Z', end: '2026-11-15T01:30:00Z' };
  const titles = ['🎵', '🎹', '🎸', '🏃‍♀️', '🏃‍♂️', '+', '++'];
  const keys = titles.map(title => calendarOccurrenceKey({ ...when, title }));
  assert.equal(new Set(keys).size, titles.length);
  for (const [i, title] of titles.entries()) {
    assert.equal(calendarOccurrenceKey({ ...when, title: `  ${title}  ` }), keys[i]);
  }
});
