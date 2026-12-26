import { createContext, useId } from 'react'
import { toast } from 'sonner'

import { noteUnsent, type UnsentAction } from '@/api/accounts'

export const SessionCovered = createContext(false)

export function useUnsent(userId: string) {
  const id = useId()
  return {
    note: (error: unknown, action: UnsentAction) => noteUnsent(error, userId, action, id),
    dismiss: () => {
      if (toast.getToasts().some((notice) => notice.id === id)) toast.dismiss(id)
    },
  }
}
