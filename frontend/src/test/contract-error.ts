import { HttpResponse } from 'msw'

import type { ContractError } from '@/api/schema.gen'

export function refusal(code: ContractError['code'], status: number, headers?: Record<string, string>) {
  return HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status, headers })
}
