import { DismissableLayer } from 'radix-ui/internal'
import { useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

import { Button } from '@/ui/button'

import { SignInForm } from './sign-in'

function UnreadSession({ titleId, onRetry }: { titleId: string; onRetry: () => Promise<void> }) {
  const [reading, setReading] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const busy = useRef(false)
  useLayoutEffect(() => button.current?.focus(), [])

  async function retry() {
    if (busy.current) return
    busy.current = true
    setReading(true)
    try {
      await onRetry()
    } finally {
      busy.current = false
      setReading(false)
    }
  }

  return (
    <>
      <h1 id={titleId}>서버 상태를 확인할 수 없습니다</h1>
      <p role="status" className="text-muted-foreground">
        {reading ? '세션 확인 중' : '서버 연결을 확인하세요.'}
      </p>
      <Button ref={button} variant="outline" type="button" className="w-full" onClick={() => void retry()}>
        다시 시도
      </Button>
    </>
  )
}

/**
 * 쓰던 화면을 그대로 둔 채 모두 덮고 같은 계정의 로그인을 받는다. `showModal`이 이미 열린 창까지 포함해 아래를
 * 모두 비활성으로 만든다.
 */
export function Relogin({
  email,
  confirming,
  unread,
  onSignedIn,
  onSwitch,
  onRetry,
}: {
  email: string
  /** 로그인한 뒤 지금 권한을 확인하는 중이다. */
  confirming: boolean
  /** 로그인한 뒤 세션이나 권한을 읽지 못했다. */
  unread: boolean
  onSignedIn: () => Promise<void>
  onSwitch: () => void
  onRetry: () => Promise<void>
}) {
  // 늦게 온 로그인 응답이 다른 계정의 쿠키를 덮지 않게, 답을 기다리는 동안 계정을 바꾸지 못하게 한다.
  const [pending, setPending] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  const id = useId()

  useLayoutEffect(() => {
    const node = dialog.current
    if (!node) return
    node.showModal()
    node.querySelector<HTMLInputElement>('input[name="password"]')?.focus()
    // 아래에 열린 창이 Esc를 먼저 받아 닫히지 않게 가장 앞에서 막는다.
    function holdEscape(event: KeyboardEvent) {
      if (event.key !== 'Escape') return
      event.preventDefault()
      event.stopImmediatePropagation()
    }
    window.addEventListener('keydown', holdEscape, true)
    return () => {
      window.removeEventListener('keydown', holdEscape, true)
      node.close()
    }
  }, [])

  return createPortal(
    // 아래에 열린 창이 여기를 누른 것을 창 바깥을 누른 것으로 보고 닫히지 않게 한다.
    <DismissableLayer.Branch asChild>
      <dialog
        ref={dialog}
        data-relogin=""
        aria-labelledby={`${id}-title`}
        aria-describedby={unread ? undefined : `${id}-description`}
        // 창이 열리면 body가 누름과 스크롤을 막는다.
        className="bg-background text-foreground pointer-events-auto fixed inset-0 m-0 h-dvh max-h-none w-full max-w-none place-items-center overflow-auto border-0 p-4 open:grid"
        onCancel={(event) => event.preventDefault()}
        onClose={(event) => {
          if (!event.currentTarget.open) event.currentTarget.showModal()
        }}
        onKeyDown={(event) => event.stopPropagation()}
        onWheel={(event) => event.stopPropagation()}
        onTouchMove={(event) => event.stopPropagation()}
      >
        <div className="bg-card flex w-full max-w-[360px] min-w-0 flex-col gap-4 rounded-[14px] border p-6">
          {unread ? (
            <UnreadSession titleId={`${id}-title`} onRetry={onRetry} />
          ) : (
            <>
              <h1 id={`${id}-title`}>로그인 세션이 만료되었습니다</h1>
              <p id={`${id}-description`} className="text-sm leading-5">
                다시 로그인하면 쓰던 내용을 이어서 쓸 수 있습니다.
              </p>
              <SignInForm fixedEmail={email} locked={confirming} onPendingChange={setPending} onSignedIn={onSignedIn} />
              <div className="flex flex-col items-start gap-1">
                <Button
                  variant="link"
                  type="button"
                  className="h-auto p-0"
                  aria-describedby={`${id}-discard`}
                  disabled={pending || confirming}
                  onClick={onSwitch}
                >
                  다른 계정으로 로그인
                </Button>
                <p id={`${id}-discard`} className="text-muted-foreground text-xs leading-4">
                  쓰던 내용은 사라집니다.
                </p>
              </div>
            </>
          )}
        </div>
      </dialog>
    </DismissableLayer.Branch>,
    document.body,
  )
}
