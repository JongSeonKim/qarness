import { useEffect } from 'react'
import { toast } from 'sonner'

import { useEnvironment } from '@/domain/environment-context'

import { clearPcMarks, noteAwaitingPc, readPcMarks } from './pc-arrival-marks'

/** 이 탭이 기다리던 PC가 연결되면 한 번 알린다. 새로 열었을 때 이미 연결돼 있으면 알리지 않는다. */
export function PcArrivalNotice() {
  const { userId, view, asOf } = useEnvironment()
  useEffect(() => {
    if (!view) return
    const { since, name } = readPcMarks(userId)
    if (view.pendingPairing) {
      if (since === null) noteAwaitingPc(userId, asOf)
      return
    }
    if (since === null || asOf < since) return
    const gone = view.connection === 'none' || view.connection === 'disconnected'
    if (view.connection !== 'connected' && !gone) return
    clearPcMarks(userId)
    if (!gone) toast(name ? `${name}에 다시 연결했습니다.` : 'PC가 연결됐습니다.')
  }, [userId, view, asOf])
  return null
}
