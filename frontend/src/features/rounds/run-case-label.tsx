import type { RoundViewCase } from '@/api/schema.gen'

// 긴 행에서도 두 보기의 TC 첫 줄을 같은 자리에 둔다.
export const runCaseCell = 'border-b py-2 align-top font-medium'
export const runCaseLink = 'focus-visible:underline'

export function RunCaseLabel({ tcKey, name }: Pick<RoundViewCase, 'tcKey' | 'name'>) {
  return (
    <>
      <span className="text-muted-foreground font-mono">{tcKey}</span> <span className="text-foreground">{name}</span>
    </>
  )
}
