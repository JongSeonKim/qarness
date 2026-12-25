import { createContext } from 'react'

import type { CaseDetail, CaseInput } from '@/api/schema.gen'

export interface CaseDraft {
  base: CaseDetail
  input: CaseInput
}

export const CaseDraftContext = createContext<{
  draft: CaseDraft | null
  setDraft: (draft: CaseDraft | null) => void
} | null>(null)
