import test from 'node:test';
import assert from 'node:assert/strict';
import { peekFreeMessageState, consumeFreeMessage } from '../../src/js/chatbot/rate-limit.js';
import { CLIENT_CHAT_RATE_KEY } from '../../src/js/chatbot/constants.js';

test('the free-message badge rolls over at local midnight across clock and calendar changes', t => {
  // a5433834 fixed the badge resetting at UTC midnight for visitors in India.
  const originalZone = process.env.TZ;
  const originalStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  t.after(() => {
    if (originalZone === undefined) delete process.env.TZ;
    else process.env.TZ = originalZone;
    if (originalStorage) Object.defineProperty(globalThis, 'localStorage', originalStorage);
    else delete globalThis.localStorage;
  });
  const store = new Map();
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: {
      getItem: key => store.get(key) ?? null,
      setItem: (key, value) => store.set(key, value),
    },
  });
  t.mock.timers.enable({ apis: ['Date'] });

  const zones = [
    'UTC',
    'America/Los_Angeles',
    'Asia/Kolkata',
    'Asia/Kathmandu',
    'Australia/Lord_Howe',
    'Pacific/Chatham',
    'Pacific/Kiritimati',
  ];
  // Include 23h, 25h, and half-hour DST changes, leap day, and year rollover.
  const dates = [
    '2024-02-29',
    '2024-03-10',
    '2024-04-07',
    '2024-10-06',
    '2024-11-03',
    '2026-11-10',
    '2026-12-31',
  ];
  const limit = 5;
  for (const zone of zones) {
    process.env.TZ = zone;
    for (const date of dates) {
      const [year, month, day] = date.split('-').map(Number);
      const start = new Date(year, month - 1, day).getTime();
      const end = new Date(year, month - 1, day + 1).getTime();
      const previousDate = new Date(Date.UTC(year, month - 1, day - 1)).toISOString().slice(0, 10);
      const nextDate = new Date(Date.UTC(year, month - 1, day + 1)).toISOString().slice(0, 10);
      store.set(CLIENT_CHAT_RATE_KEY, JSON.stringify({ day: previousDate, count: 3 }));
      let storedDate = previousDate;
      let count = 3;
      // Exercise both edges to the millisecond, plus every hour of the local day.
      const samples = [start - 1];
      for (let instant = start; instant < end; instant += 3_600_000) samples.push(instant);
      samples.push(end - 1, end);
      for (const instant of samples) {
        t.mock.timers.setTime(instant);
        const expectedDate = instant < start ? previousDate : instant < end ? date : nextDate;
        if (storedDate !== expectedDate) count = 0;
        const state = { date: expectedDate, count, remaining: Math.max(0, limit - count), limit };
        const context = `${zone} ${new Date(instant).toISOString()}`;
        assert.deepEqual(peekFreeMessageState(limit), state, context);
        storedDate = expectedDate;
        count++;
        assert.deepEqual(
          consumeFreeMessage(limit),
          {
            date: expectedDate,
            count,
            remaining: Math.max(0, limit - count),
            limit,
          },
          context
        );
        assert.deepEqual(
          JSON.parse(store.get(CLIENT_CHAT_RATE_KEY)),
          { date: expectedDate, count },
          context
        );
      }
    }
  }
});
