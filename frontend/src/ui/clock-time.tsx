import { formatDateTime, formatTime, formatTimeWithSeconds } from './date-time'

/** 시각만 보이고, 날짜까지는 낭독 이름과 도움말에 둔다. */
export function ClockTime({ value, seconds = false }: { value: string; seconds?: boolean }) {
  return (
    <time dateTime={value} title={formatDateTime(value)} aria-label={formatDateTime(value)}>
      {seconds ? formatTimeWithSeconds(value) : formatTime(value)}
    </time>
  )
}
