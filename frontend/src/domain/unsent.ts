import { createContext, useId } from 'react'
import { toast } from 'sonner'

import { noteUnsent, type UnsentAction } from '@/api/accounts'

export const SessionCovered = createContext(false)

/** 다시 로그인한 뒤 저장에 성공하면 이 폼의 실패 안내만 거둔다. */
export function useUnsent(userId: string) {
  const id = useId()
  return {
    note: (error: unknown, action: UnsentAction) => noteUnsent(error, userId, action, id),
    dismiss: () => {
      if (toast.getToasts().some((notice) => notice.id === id)) toast.dismiss(id)
    },
  }
}
