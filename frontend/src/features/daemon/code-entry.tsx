import { type FormEvent, useRef, useState } from 'react'

import { AccountError, isSessionExpired, tabUser } from '@/api/accounts'
import { enterDeviceCode } from '@/api/daemon'
import type { CurrentUser } from '@/api/schema.gen'
import { confirmSession } from '@/domain/environment-context'
import { Button } from '@/ui/button'
import { lockedButtonClass } from '@/ui/form'
import { Input } from '@/ui/input'
import { useMountedRef } from '@/ui/use-mounted-ref'
import { useRetryCountdown } from '@/ui/use-retry-countdown'

import { ConnectCard, HelpLink, SwitchAccountLink } from './connect-card'
import { actionFailedMessage } from './pairing-copy'

// 서버가 받는 형식이다. 맞지 않는 코드는 보내지 않아 입력 횟수에 들지 않는다.
const userCodePattern = /^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$/
const notFoundMessage = '연결 요청을 찾을 수 없습니다. 코드를 확인하거나 PC에서 다시 시작하세요.'

type Notice =
  { kind: 'error'; message: string; invalid: boolean; otherAccount?: boolean } | { kind: 'limited'; retryAfter: number }

function tidyUserCode(input: string) {
  const letters = input.replace(/[\s\p{Pd}\u2212]/gu, '').toUpperCase()
  return letters.length === 8 ? `${letters.slice(0, 4)}-${letters.slice(4)}` : letters
}

function limitMessage(seconds: number) {
  return `입력 횟수를 넘었습니다. ${seconds}초 뒤 다시 입력하세요.`
}

function refusalNotice(error: unknown, email: string): Notice {
  const code = error instanceof AccountError ? error.code : null
  const invalid = (message: string): Notice => ({ kind: 'error', message, invalid: true })
  if (code === 'NOT_FOUND') return invalid(notFoundMessage)
  if (code === 'WRONG_OWNER') {
    return {
      kind: 'error',
      message: `다른 계정의 PC입니다. 지금 ${email} 계정입니다. 이 PC를 연결한 계정으로 로그인하세요.`,
      invalid: true,
      otherAccount: true,
    }
  }
  // 남은 시간을 주지 않은 횟수 초과다. 셀 것이 없으므로 문구만 보인다.
  if (code === 'RATE_LIMITED')
    return { kind: 'error', message: '입력 횟수를 넘었습니다. 잠시 뒤 다시 입력하세요.', invalid: false }
  if (code === 'PAIRING_EXPIRED') return invalid('연결 요청의 기한이 지났습니다. PC에서 연결을 다시 시작하세요.')
  if (code === 'UNAVAILABLE') return { kind: 'error', message: '서버 상태를 확인할 수 없습니다', invalid: false }
  return { kind: 'error', message: actionFailedMessage, invalid: false }
}

export function CodeEntry({
  user,
  refresh,
  reload,
  signOut,
  onOpen,
}: {
  user: CurrentUser
  refresh: () => Promise<void>
  reload: () => Promise<string | null>
  signOut: () => Promise<void>
  onOpen: (pairingId: string) => Promise<void>
}) {
  const [code, setCode] = useState('')
  const [notice, setNotice] = useState<Notice | null>(null)
  const [pending, setPending] = useState(false)
  const { remaining, start, reset } = useRetryCountdown()
  const input = useRef<HTMLInputElement>(null)
  const pendingRef = useRef(false)
  const composing = useRef(false)
  const mounted = useMountedRef()
  const waiting = notice?.kind === 'limited' && remaining > 0
  const invalid = notice?.kind === 'error' && notice.invalid

  function show(next: Notice) {
    setNotice(next)
    input.current?.focus()
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (composing.current || pendingRef.current || waiting) return
    const userCode = tidyUserCode(code)
    setCode(userCode)
    reset()
    if (!userCode) return show({ kind: 'error', message: '기기 코드를 입력하세요.', invalid: true })
    if (!userCodePattern.test(userCode)) return show({ kind: 'error', message: notFoundMessage, invalid: true })
    pendingRef.current = true
    setPending(true)
    // 같은 오류가 다시 와도 화면낭독기가 새로 읽도록 비우고 보낸다.
    setNotice(null)
    try {
      const { pairingId } = await enterDeviceCode({ userCode })
      // 응답을 기다리는 사이 다른 화면으로 옮겼으면 끌어오지 않는다.
      if (mounted.current && tabUser() === user.id) await onOpen(pairingId)
    } catch (error) {
      const session = await confirmSession(error, user.id, reload)
      if (session.state === 'left') return
      if (isSessionExpired(error)) {
        await refresh()
        return
      }
      if (session.state !== 'other') return show({ kind: 'error', message: actionFailedMessage, invalid: false })
      if (error instanceof AccountError && error.code === 'RATE_LIMITED' && error.retryAfter > 0) {
        start(error.retryAfter)
        show({ kind: 'limited', retryAfter: error.retryAfter })
        return
      }
      show(refusalNotice(error, user.email))
    } finally {
      pendingRef.current = false
      setPending(false)
    }
  }

  function edit(value: string) {
    setCode(value)
    if (!waiting) setNotice(null)
  }

  return (
    <ConnectCard>
      <form
        noValidate
        className="stack"
        onSubmit={(event) => void submit(event)}
        onCompositionStart={() => {
          composing.current = true
        }}
        onCompositionEnd={() => {
          composing.current = false
        }}
        onKeyDown={(event) => {
          // 조합 중인 글자를 확정하는 Enter로는 보내지 않는다.
          if (event.key === 'Enter' && (composing.current || event.nativeEvent.isComposing || event.keyCode === 229))
            event.preventDefault()
        }}
      >
        <p>PC에 표시된 코드를 입력하세요.</p>
        <label>
          기기 코드
          <Input
            ref={input}
            className="h-[37px] rounded-[10px] text-[22px] leading-5 tracking-[0.12em] md:text-[22px]"
            autoComplete="off"
            autoCapitalize="characters"
            spellCheck={false}
            readOnly={pending}
            aria-invalid={invalid || undefined}
            aria-describedby="pair-code-hint pair-code-error"
            value={code}
            onChange={(event) => edit(event.target.value)}
          />
        </label>
        <p id="pair-code-hint" className="text-muted-foreground text-xs leading-4">
          영문 8자 · 예: MNPQ-RSTV
        </p>
        {/* 횟수 초과는 처음 문장만 읽는다. 줄어드는 초는 아래의 낭독하지 않는 문장이 보인다. */}
        <p
          id="pair-code-error"
          role="alert"
          className={waiting ? 'sr-only' : 'text-destructive [overflow-wrap:anywhere] empty:sr-only'}
        >
          {notice?.kind === 'error' ? notice.message : waiting ? limitMessage(notice.retryAfter) : null}
        </p>
        {waiting && (
          <p aria-hidden="true" className="text-destructive">
            {limitMessage(remaining)}
          </p>
        )}
        {notice?.kind === 'error' && notice.otherAccount && <SwitchAccountLink signOut={signOut} />}
        <div>
          <Button type="submit" disabled={waiting} aria-disabled={pending} className={lockedButtonClass}>
            다음
          </Button>
        </div>
      </form>
      <div>
        <HelpLink hash="connect-failed" label="연결이 안 될 때" />
      </div>
    </ConnectCard>
  )
}
