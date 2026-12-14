import { type ComponentProps, useId } from 'react'

export function TextInput({
  label,
  hint,
  error,
  ...props
}: ComponentProps<'input'> & { label: string; hint?: string; error?: string }) {
  const id = useId()
  return (
    <div className="flex flex-col gap-1">
      <label className="font-semibold text-ink" htmlFor={id}>
        {label}
      </label>
      <input
        {...props}
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : hint ? `${id}-hint` : undefined}
        className="min-h-9 w-full rounded-md border border-line2 bg-white px-3 text-ink aria-invalid:border-tone-red-fg"
      />
      {hint && (
        <p id={`${id}-hint`} className="text-sm text-muted">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="text-sm text-tone-red-fg">
          {error}
        </p>
      )}
    </div>
  )
}
