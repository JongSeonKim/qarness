import { type ReactNode, useState } from 'react'

import { type CaseDraft, CaseDraftContext } from './case-draft'

export function CaseDraftScope({ children }: { children: ReactNode }) {
  const [draft, setDraft] = useState<CaseDraft | null>(null)
  return <CaseDraftContext.Provider value={{ draft, setDraft }}>{children}</CaseDraftContext.Provider>
}
