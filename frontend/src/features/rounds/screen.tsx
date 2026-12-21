import type { ProjectView } from '@/api/schema.gen'
import { Button } from '@/ui/button'

export interface Scope {
  user: string
  project: ProjectView
}
export function Failure({ retry }: { retry: () => void }) {
  return (
    <div role="alert">
      회차 정보를 불러오지 못했습니다.{' '}
      <Button variant="outline" onClick={retry}>
        다시 시도
      </Button>
    </div>
  )
}
export const noWrite = '회차를 만들 권한이 없습니다.'
export const card = 'bg-card min-w-0 rounded-[14px] border p-4 grid gap-4'
