import { Link } from '@tanstack/react-router'
import { type ReactNode, type Ref, useRef, useState } from 'react'

import { EntryCard } from '@/ui/entry-card'

export function ConnectCard({ headingRef, children }: { headingRef?: Ref<HTMLHeadingElement>; children: ReactNode }) {
  return (
    <EntryCard wide>
      <div className="stack min-w-0">
        <h1 ref={headingRef} tabIndex={-1} className="outline-none focus-visible:outline-none">
          PC 연결
        </h1>
        {children}
      </div>
    </EntryCard>
  )
}

export function HelpLink({ hash, label = '도움말 보기' }: { hash: string; label?: string }) {
  return (
    <Link to="/settings/help" hash={hash} className="text-link text-sm leading-5 underline underline-offset-4">
      {label}
    </Link>
  )
}

/** 지금 세션을 끝낸다. 주소는 그대로라 로그인하면 같은 연결 화면으로 돌아온다. */
export function SwitchAccountLink({ signOut }: { signOut: () => Promise<void> }) {
  const [pending, setPending] = useState(false)
  const [failed, setFailed] = useState(false)
  // 다시 그리기 전에 또 눌러도 로그아웃은 한 번만 보낸다.
  const leaving = useRef(false)

  async function leave() {
    if (leaving.current) return
    leaving.current = true
    setPending(true)
    setFailed(false)
    try {
      await signOut()
    } catch {
      leaving.current = false
      setFailed(true)
      setPending(false)
    }
  }

  return (
    <div className="flex flex-col gap-1">
      <button
        type="button"
        aria-disabled={pending}
        className="text-link w-fit cursor-pointer text-left text-sm leading-5 underline underline-offset-4 aria-disabled:opacity-50"
        onClick={() => void leave()}
      >
        로그아웃하고 다른 계정으로 로그인
      </button>
      {failed && (
        <p role="alert" className="text-destructive">
          로그아웃하지 못했습니다. 다시 시도하세요.
        </p>
      )}
    </div>
  )
}
