import test from 'node:test'
import assert from 'node:assert/strict'
import { dueIso, maskDate, maskTime, parseDate, parseTime } from './date.js'

test('date and time masks add separators to digit-only input and normalize pasted text', () => {
  assert.equal(maskDate('17122026'), '17.12.2026')
  assert.equal(maskDate('17/12/2026'), '17.12.2026')
  assert.equal(maskDate('171'), '17.1')
  assert.equal(maskTime('0930'), '09:30')
  assert.equal(maskTime('09.30'), '09:30')
  assert.equal(maskTime('093'), '09:3')
})

test('incomplete or impossible dates and times cannot become a deadline', () => {
  assert.equal(parseDate('29.02.2025'), null)
  assert.equal(parseDate('29.02.2024'), '2024-02-29')
  assert.equal(parseTime('23:59'), '23:59')
  assert.equal(parseTime('24:00'), null)
  assert.equal(parseTime('12:60'), null)
  assert.equal(dueIso('17.12.2026', '09:3'), null)
  assert.equal(dueIso('17.12.2026', '24:00'), null)
  assert.match(dueIso('17.12.2026', '09:30'), /^2026-12-17T/)
})
