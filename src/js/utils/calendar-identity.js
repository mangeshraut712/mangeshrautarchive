export function calendarOccurrenceKey(entry) {
  const title = String(entry.title || entry.text || '')
    .normalize('NFKC')
    .toLocaleLowerCase('en')
    .trim();
  // A title made entirely of symbols still distinguishes simultaneous events.
  const normalizedTitle = title.replace(/[^\p{L}\p{N}]+/gu, ' ').trim() || title;
  return [
    normalizedTitle,
    new Date(entry.start || entry.startAt).toISOString(),
    new Date(entry.end || entry.endAt).toISOString(),
    Boolean(entry.allDay),
  ].join('|');
}
