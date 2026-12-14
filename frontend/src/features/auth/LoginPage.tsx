import { useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'

import { ApiError, login } from '@/api/console'
import { currentUserQuery } from '@/api/queries'
import { Button } from '@/ui/Button'
import { FormError } from '@/ui/Feedback'
import { TextInput } from '@/ui/TextInput'

import { AuthFrame } from './AuthFrame'
import { textField } from './formData'
import { submissionMessage, useSubmission } from './useSubmission'

const messages = {
  INVALID_CREDENTIALS: '이메일 또는 암호가 올바르지 않습니다.',
  ORIGIN_MISMATCH: '설정된 주소로 접속한 뒤 다시 시도하세요.',
  INVALID_PAYLOAD: '이메일 또는 암호의 형식을 확인하세요.',
}

export function LoginPage() {
  const queryClient = useQueryClient()
  const [errors, setErrors] = useState<{ email?: string; password?: string }>({})
  const { pending, error, retryAfter, run, clearError } = useSubmission()

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    const email = textField(data, 'email').trim()
    const password = textField(data, 'password')
    const emailError = email ? undefined : '이메일을 입력하세요.'
    const passwordError = password ? undefined : '암호를 입력하세요.'
    setErrors({ email: emailError, password: passwordError })
    clearError()
    const passwordInput = form.elements.namedItem('password')
    if (emailError || passwordError) {
      const input = form.elements.namedItem(emailError ? 'email' : 'password')
      if (input instanceof HTMLInputElement) input.focus()
      return
    }

    void run(
      async () => {
        const user = await login({ email, password })
        queryClient.setQueryData(currentUserQuery.queryKey, user)
      },
      (failure) => {
        if (failure instanceof ApiError && failure.status === 401 && passwordInput instanceof HTMLInputElement) {
          passwordInput.value = ''
          passwordInput.focus()
        }
      },
    )
  }

  const message = submissionMessage(error, messages, retryAfter)
  return (
    <AuthFrame title="로그인">
      {message && <FormError>{message}</FormError>}
      <form method="post" noValidate onSubmit={submit} className="flex flex-col gap-4">
        <TextInput label="이메일" type="email" name="email" autoComplete="username" required error={errors.email} />
        <TextInput
          label="암호"
          type="password"
          name="password"
          autoComplete="current-password"
          required
          error={errors.password}
        />
        <Button type="submit" kind="primary" disabled={pending || Boolean(retryAfter)}>
          {pending ? '로그인하는 중' : '로그인'}
        </Button>
      </form>
    </AuthFrame>
  )
}
