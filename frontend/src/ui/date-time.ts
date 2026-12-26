const two = (number: number) => number.toString().padStart(2, '0')

export function formatTime(value: string | number) {
  const date = new Date(value)
  return `${two(date.getHours())}:${two(date.getMinutes())}`
}

export function formatTimeWithSeconds(value: string | number) {
  return `${formatTime(value)}:${two(new Date(value).getSeconds())}`
}

// Intl의 한국어 날짜 표기는 실행 환경마다 구분 기호가 달라 직접 조합한다.
export function formatDateTime(value: string) {
  const date = new Date(value)
  const day = `${date.getFullYear()}. ${date.getMonth() + 1}. ${date.getDate()}.`
  return `${day} ${two(date.getHours())}:${two(date.getMinutes())}:${two(date.getSeconds())}`
}

export function formatLongDate(value: string) {
  const date = new Date(value)
  return `${date.getFullYear()}년 ${date.getMonth() + 1}월 ${date.getDate()}일`
}

function shortDate(date: Date, reference: Date) {
  const day = `${date.getMonth() + 1}. ${date.getDate()}.`
  return date.getFullYear() === reference.getFullYear() ? day : `${date.getFullYear()}. ${day}`
}

export function formatDate(value: string, reference = new Date()) {
  return shortDate(new Date(value), reference)
}

export function formatRelative(value: string) {
  const minutes = Math.floor((Date.now() - Date.parse(value)) / 60000)
  if (minutes < 1) return '방금 전'
  if (minutes < 60) return `${minutes}분 전`
  if (minutes < 1440) return `${Math.floor(minutes / 60)}시간 전`
  return `${Math.floor(minutes / 1440)}일 전`
}

export function formatShortDateTime(value: string, reference = new Date()) {
  const date = new Date(value)
  return `${shortDate(date, reference)} ${two(date.getHours())}:${two(date.getMinutes())}`
}

export function formatMonthDayTime(value: string) {
  const date = new Date(value)
  return `${two(date.getMonth() + 1)}. ${two(date.getDate())}. ${formatTime(value)}`
}
