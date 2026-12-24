import { HttpResponse } from 'msw'

import type { ContractError } from '@/api/schema.gen'

/** 계약의 오류 코드로 답하는 거절이다. */
export function refusal(code: ContractError['code'], status: number, headers?: Record<string, string>) {
  return HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status, headers })
}
