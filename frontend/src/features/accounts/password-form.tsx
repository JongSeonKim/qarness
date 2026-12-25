import { type ChangeEvent, type FormEvent, useEffect, useRef, useState } from 'react'

import { AccountError, changePassword } from '@/api/accounts'
import { accountCardClass, cardTitleClass } from '@/features/accounts/account-card'
import { Alert, AlertDescription } from '@/ui/alert'
import { Button } from '@/ui/button'
import { EntryCard } from '@/ui/entry-card'
import { formText, lockedButtonClass } from '@/ui/form'
import { PasswordField } from '@/ui/password-field'

const rules = '8~64자, 영문자와 숫자를 각각 하나 이상 포함하세요.'
const passwordRules = { passwordrules: 'minlength: 8; maxlength: 64; required: lower, upper; required: digit;' }

function validPassword(value: string) {
  const length = Array.from(value).length
  return length >= 8 && length <= 64 && /[A-Za-z]/.test(value) && /[0-9]/.test(value)
}

export function PasswordForm({
  refresh,
  expire,
  signOut,
  restricted = false,
}: {
  refresh: () => Promise<void>
  expire: () => Promise<void>
  signOut: () => Promise<void>
  restricted?: boolean
}) {
  const [currentError, setCurrentError] = useState('')
  const [newError, setNewError] = useState('')
  const [confirmError, setConfirmError] = useState('')
  const [feedback, setFeedback] = useState('')
  const [success, setSuccess] = useState(false)
  const [pending, setPending] = useState(false)
  const pendingRef = useRef(false)
  const currentInput = useRef<HTMLInputElement>(null)
  const newInput = useRef<HTMLInputElement>(null)
  const confirmInput = useRef<HTMLInputElement>(null)
  const submitButton = useRef<HTMLButtonElement>(null)
  // 보내는 동안 비활성인 칸에는 초점을 둘 수 없어 다시 열린 뒤에 옮긴다.
  const errorTarget = useRef<HTMLInputElement | null>(null)
  const focusedOnSubmit = useRef<Element | null>(null)

  useEffect(() => {
    if (pending) return
    const lost = document.activeElement === document.body ? focusedOnSubmit.current : null
    const target = errorTarget.current ?? lost
    errorTarget.current = null
    focusedOnSubmit.current = null
    if (target instanceof HTMLElement) target.focus()
  }, [pending])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!restricted && pendingRef.current) return
    const form = event.currentTarget
    const data = new FormData(form)
    const currentPassword = formText(data, 'current')
    const newPassword = formText(data, 'new')
    const confirmPassword = formText(data, 'confirm')
    setSuccess(false)
    setFeedback('')
    setCurrentError('')
    const ok = validPassword(newPassword)
    const mismatched = newPassword !== confirmPassword
    setNewError(ok ? '' : '암호 조건을 모두 충족해 주세요.')
    setConfirmError(mismatched ? '새 암호와 암호 확인이 일치하지 않습니다.' : '')
    if (!ok) {
      newInput.current?.focus()
      return
    }
    if (mismatched) {
      confirmInput.current?.focus()
      return
    }
    if (!restricted) {
      pendingRef.current = true
    }
    focusedOnSubmit.current = document.activeElement
    setPending(true)
    try {
      await changePassword(restricted ? { newPassword } : { newPassword, currentPassword })
      form.reset()
      setSuccess(true)
      setFeedback('암호를 바꿨습니다.')
      if (restricted) {
        await refresh()
      } else {
        submitButton.current?.focus()
      }
    } catch (error) {
      if (error instanceof AccountError && error.code === 'SESSION_EXPIRED' && !restricted) {
        form.reset()
        await refresh()
        return
      }
      if (
        restricted &&
        error instanceof AccountError &&
        ['SESSION_EXPIRED', 'TEMPORARY_PASSWORD_EXPIRED'].includes(error.code)
      ) {
        form.reset()
        await expire()
        return
      }
      if (error instanceof AccountError && error.code === 'INVALID_PAYLOAD') {
        if (!restricted && Array.from(currentPassword).length > 1024) {
          setCurrentError('암호는 1,024자까지 입력할 수 있습니다.')
          errorTarget.current = currentInput.current
        } else {
          setNewError('암호 규칙을 확인하고 이전 암호와 다른 값을 입력하세요.')
          errorTarget.current = newInput.current
        }
      } else if (error instanceof AccountError && error.code === 'INVALID_CREDENTIALS') {
        if (restricted) {
          setFeedback('현재 암호가 올바르지 않습니다.')
        } else {
          setCurrentError('현재 암호가 올바르지 않습니다.')
          errorTarget.current = currentInput.current
        }
      } else if (error instanceof AccountError && error.code === 'RATE_LIMITED') {
        setFeedback(`암호 확인 시도가 너무 많습니다. ${error.retryAfter}초 후 다시 시도하세요.`)
      } else {
        setFeedback('암호를 바꾸지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.')
      }
    } finally {
      if (!restricted) pendingRef.current = false
      setPending(false)
    }
  }

  async function exit() {
    setPending(true)
    try {
      await signOut()
    } catch {
      setFeedback('로그아웃하지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.')
    } finally {
      setPending(false)
    }
  }

  function newChanged(event: ChangeEvent<HTMLInputElement>) {
    if (newError) setNewError('')
    if (!confirmError) return
    const confirm = event.currentTarget.form?.elements.namedItem('confirm')
    if (confirm instanceof HTMLInputElement && confirm.value === event.currentTarget.value) setConfirmError('')
  }

  function confirmChanged() {
    if (confirmError) setConfirmError('')
  }

  function currentChanged() {
    if (currentError) setCurrentError('')
  }

  const Heading = restricted ? 'h1' : 'h2'
  const form = (
    <form className={restricted ? 'stack' : accountCardClass} onSubmit={submit}>
      <Heading className={restricted ? undefined : cardTitleClass}>{restricted ? '암호 바꾸기' : '암호 변경'}</Heading>
      {restricted && feedback && !success && (
        <Alert variant="danger">
          <AlertDescription>{feedback}</AlertDescription>
        </Alert>
      )}
      <div className={restricted ? 'contents' : 'mt-1 flex flex-col gap-3'}>
        {!restricted && (
          <div className="flex flex-col gap-[5px]">
            <PasswordField
              ref={currentInput}
              label="현재 암호"
              name="current"
              autoComplete="current-password"
              aria-invalid={currentError ? true : undefined}
              aria-describedby={currentError ? 'current-error' : undefined}
              required
              disabled={pending}
              onChange={currentChanged}
            />
            {currentError && (
              <p id="current-error" role="alert" className="text-destructive">
                {currentError}
              </p>
            )}
          </div>
        )}
        <div className={restricted ? 'grid gap-2' : 'flex flex-col gap-[5px]'}>
          <PasswordField
            ref={newInput}
            label="새 암호"
            name="new"
            autoComplete="new-password"
            {...passwordRules}
            aria-invalid={newError ? true : undefined}
            aria-describedby={newError ? 'password-rules password-error' : 'password-rules'}
            required
            disabled={pending}
            onChange={newChanged}
          />
          <p className="text-muted-foreground text-xs leading-4" id="password-rules">
            {rules}
          </p>
          {newError && (
            <p id="password-error" role="alert" className="text-destructive">
              {newError}
            </p>
          )}
        </div>
        <div className={restricted ? 'grid gap-2' : 'flex flex-col gap-[5px]'}>
          <PasswordField
            ref={confirmInput}
            label="새 암호 확인"
            name="confirm"
            autoComplete="new-password"
            required
            disabled={pending}
            aria-invalid={confirmError ? true : undefined}
            aria-describedby={confirmError ? 'confirm-error' : undefined}
            onChange={confirmChanged}
          />
          {confirmError && (
            <p id="confirm-error" role="alert" className="text-destructive">
              {confirmError}
            </p>
          )}
        </div>
      </div>
      {restricted ? (
        <Button disabled={pending}>저장</Button>
      ) : (
        <>
          <Button
            ref={submitButton}
            type="submit"
            aria-disabled={pending}
            className={`self-start ${lockedButtonClass}`}
          >
            암호 바꾸기
          </Button>
          <p className="text-muted-foreground text-xs leading-4">현재 암호를 모르면 관리자에게 재설정을 요청하세요.</p>
          {feedback && <p role={success ? 'status' : 'alert'}>{feedback}</p>}
        </>
      )}
      {restricted && feedback && success && <p role="status">{feedback}</p>}
      {restricted && (
        <Button variant="outline" type="button" onClick={() => void exit()} disabled={pending}>
          로그아웃
        </Button>
      )}
    </form>
  )

  return restricted ? <EntryCard>{form}</EntryCard> : form
}
