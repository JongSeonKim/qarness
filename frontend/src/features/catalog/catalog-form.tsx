import { type QueryKey, useMutation, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'

import { catalogError } from '@/api/catalog'
import { Button } from '@/ui/button'

export function CatalogForm({
  title,
  save,
  refresh,
  done,
  saveDisabled = false,
  loadError,
  validate,
  children,
}: {
  title: string
  save: (form: FormData) => Promise<unknown>
  refresh: QueryKey[]
  done: () => void
  saveDisabled?: boolean
  loadError?: Error | null
  validate?: (form: HTMLFormElement) => boolean
  children: ReactNode
}) {
  const client = useQueryClient()
  const action = useMutation({
    mutationFn: save,
    onSuccess: async () => {
      await Promise.all(refresh.map((queryKey) => client.invalidateQueries({ queryKey })))
      done()
    },
  })
  const error = action.error ?? loadError
  return (
    <form
      className="stack rounded-lg border bg-white p-4"
      onSubmit={(event) => {
        event.preventDefault()
        if (validate && !validate(event.currentTarget)) return
        action.mutate(new FormData(event.currentTarget))
      }}
    >
      <h2>{title}</h2>
      {children}
      <div className="flex gap-3">
        <Button disabled={action.isPending || saveDisabled}>저장</Button>
        <Button variant="outline" type="button" onClick={done}>
          취소
        </Button>
      </div>
      {error && <p role="alert">{catalogError(error)}</p>}
    </form>
  )
}
