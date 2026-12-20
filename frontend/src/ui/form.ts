export const lockedButtonClass = 'aria-disabled:opacity-50'

export function formText(form: FormData, field: string) {
  const value = form.get(field)
  return typeof value === 'string' ? value : ''
}
