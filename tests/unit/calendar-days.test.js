import assert from 'node:assert/strict';
import test from 'node:test';
import { CalendarWidget } from '../../src/js/modules/calendar.js';

test('day filters, conflicts, briefs and dot colors use occurrences on the selected date', () => {
  // a97d4a2f switched the day list from anniversaries to dated provider occurrences.
  const widget = Object.create(CalendarWidget.prototype);
  widget.activeFilter = 'day';
  widget.render = () => {};
  for (let dayOfYear = 1; dayOfYear <= 366; dayOfYear++) {
    const date = new Date(Date.UTC(2024, 0, dayOfYear));
    const key = date.toISOString().slice(0, 10);
    const anniversary = key.slice(4);
    const earlier = { dateKey: `2020${anniversary}`, category: 'birthdays', text: 'Earlier' };
    const later = { dateKey: `2028${anniversary}`, category: 'events', text: 'Later' };
    const category = ['events', 'holidays', 'birthdays'][dayOfYear % 3];
    const scheduled = { dateKey: key, category, text: 'On this day' };
    const release = { dateKey: key, isChangelog: true, text: 'Release' };
    widget.reminders = [earlier, release, scheduled, later];
    widget.selectedDayFilter = key;

    assert.deepEqual(widget.getFilteredReminders(), [scheduled], key);
    assert.equal(widget.checkScheduleConflict(key).countOnDay, 1, key);
    const brief = widget.generateDailyBrief(key);
    assert.deepEqual(brief.items, [scheduled], key);
    assert.equal(brief.totalCount, 1, key);
    assert.ok(brief.summaryText.includes(scheduled.text), key);
    const expectedColor = { events: 'dot-blue', holidays: 'dot-gold', birthdays: 'dot-pink' };
    assert.equal(
      widget.getEventDotColor(2024, date.getUTCMonth(), date.getUTCDate()),
      expectedColor[category],
      key
    );
  }
});
