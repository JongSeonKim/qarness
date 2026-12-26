import { formatDateTime, formatTime, formatTimeWithSeconds } from './date-time'

export function ClockTime({ value, seconds = false }: { value: string; seconds?: boolean }) {
  return (
    <time dateTime={value} title={formatDateTime(value)} aria-label={formatDateTime(value)}>
      {seconds ? formatTimeWithSeconds(value) : formatTime(value)}
    </time>
  )
}
