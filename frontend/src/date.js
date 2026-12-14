export function parseDate(value) {
  const match = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(value.trim())
  if (!match) return null
  const day = Number(match[1])
  const month = Number(match[2])
  const year = Number(match[3])
  if (year < 1 || month < 1 || month > 12) return null
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0)
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
  if (day < 1 || day > days[month - 1]) return null
  return `${match[3]}-${match[2]}-${match[1]}`
}

export function formatDate(isoDate) {
  return isoDate ? `${isoDate.slice(8, 10)}.${isoDate.slice(5, 7)}.${isoDate.slice(0, 4)}` : ''
}

export function dueIso(displayDate, time = '') {
  const date = parseDate(displayDate)
  if (!date) return null
  const result = new Date(`${date}T${time || '23:59'}`)
  return Number.isNaN(result.getTime()) ? null : result.toISOString()
}
