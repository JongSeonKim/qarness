import type { RoundViewCase } from '@/api/schema.gen'

export const runCaseCell = 'border-b py-2 align-top font-medium'
export const runCaseLink = 'focus-visible:underline'

export function RunCaseLabel({ tcKey, name }: Pick<RoundViewCase, 'tcKey' | 'name'>) {
  return (
    <>
      <span className="text-muted-foreground font-mono">{tcKey}</span> <span className="text-foreground">{name}</span>
    </>
  )
}
