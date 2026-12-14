import { useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'

import { ApiError, setup } from '@/api/console'
import { currentUserQuery, readinessQuery } from '@/api/queries'
import { Button } from '@/ui/Button'
import { FormError } from '@/ui/Feedback'
import { TextInput } from '@/ui/TextInput'

import { AuthFrame } from './AuthFrame'
import { textField } from './formData'
import { submissionMessage, useSubmission } from './useSubmission'

const passwordHint = '암호는 8자 이상이며 영문 대문자, 숫자, 특수문자를 각각 하나 이상 포함해야 합니다.'
const punctuation = /[\x21-\x2f\x3a-\x40\x5b-\x60\x7b-\x7e]/
const emailPattern = /^[^\s@]+@[^\s@]+\.[^\s@]+$/u
// 32바이트를 패딩 없이 인코딩한 마지막 문자는 아래 16개 중 하나여야 한다.
const secretPattern = /^[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$/
const messages = {
  ORIGIN_MISMATCH: '설정된 주소로 접속한 뒤 다시 시도하세요.',
  INVALID_SETUP_SECRET: '설정 비밀이 일치하지 않습니다.',
  SETUP_CLOSED: '초기 설정을 완료할 수 없거나 이미 마쳤습니다.',
  INVALID_PAYLOAD: '설정 비밀, 이메일 또는 암호의 형식을 확인하세요.',
}

type Field = 'setupSecret' | 'email' | 'password' | 'confirm'

export function SetupPage() {
  const queryClient = useQueryClient()
  const [errors, setErrors] = useState<Partial<Record<Field, string>>>({})
  const { pending, error, retryAfter, run, clearError } = useSubmission()

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    const setupSecret = textField(data, 'setupSecret')
    const email = textField(data, 'email').trim()
    const password = textField(data, 'password')
    const confirm = textField(data, 'confirm')
    const fields: Partial<Record<Field, string>> = {}
    if (setupSecret.length !== 43 || !secretPattern.test(setupSecret)) {
      fields.setupSecret = '43자의 설정 비밀을 입력하세요.'
    }
    if (!emailPattern.test(email)) fields.email = '올바른 이메일을 입력하세요.'
    if (
      /[\uD800-\uDFFF]/u.test(password) ||
      [...password].length < 8 ||
      !/[A-Z]/.test(password) ||
      !/[0-9]/.test(password) ||
      !punctuation.test(password)
    ) {
      fields.password = passwordHint
    }
    if (!confirm || password !== confirm) fields.confirm = '암호 확인이 일치하지 않습니다.'
    setErrors(fields)
    clearError()
    const firstInvalid = Object.keys(fields)[0]
    if (firstInvalid) {
      const input = form.elements.namedItem(firstInvalid)
      if (input instanceof HTMLInputElement) input.focus()
      return
    }

    void run(async () => {
      await setup({ setupSecret, email, password })
      queryClient.setQueryData(currentUserQuery.queryKey, null)
      queryClient.setQueryData(readinessQuery.queryKey, 'ready')
    })
  }

  const message = submissionMessage(error, messages, retryAfter)
  const closed = error instanceof ApiError && error.code === 'SETUP_CLOSED'
  return (
    <AuthFrame title="첫 설정" description="qarness를 처음 설정합니다. 관리자 계정을 만드세요.">
      {message && <FormError>{message}</FormError>}
      {closed && (
        <Button onClick={() => void queryClient.refetchQueries({ queryKey: readinessQuery.queryKey })}>
          설정 상태 다시 확인
        </Button>
      )}
      <form method="post" noValidate onSubmit={submit} className="flex flex-col gap-4">
        <TextInput
          label="설정 비밀"
          type="password"
          name="setupSecret"
          autoComplete="off"
          required
          error={errors.setupSecret}
        />
        <TextInput label="이메일" type="email" name="email" autoComplete="username" required error={errors.email} />
        <TextInput
          label="암호"
          type="password"
          name="password"
          autoComplete="new-password"
          required
          hint={errors.password ? undefined : passwordHint}
          error={errors.password}
        />
        <TextInput
          label="암호 확인"
          type="password"
          name="confirm"
          autoComplete="new-password"
          required
          error={errors.confirm}
        />
        <Button type="submit" kind="primary" disabled={pending || Boolean(retryAfter)}>
          {pending ? '관리자 계정을 만드는 중' : '관리자 계정 만들기'}
        </Button>
      </form>
    </AuthFrame>
  )
}
