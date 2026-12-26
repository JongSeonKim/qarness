import { SlidersHorizontalIcon } from 'lucide-react'

import { Button } from '@/ui/button'
import { EmptyNotice } from '@/ui/empty-notice'

import { SheetBody, SheetFooter, SheetHead } from './settings-sheet'

export const missingProfileText = '삭제됐거나 접근할 수 없는 프로필입니다.'

// 컴포넌트로 감싸지 않는다. 편집 시트가 이 모습으로 바뀔 때 제목과 닫기 버튼이 그대로 남아 초점이 유지된다.
export function missingProfileSheet(onClose: () => void) {
  return (
    <>
      <SheetHead icon={SlidersHorizontalIcon} title="프로필을 찾을 수 없습니다" onClose={onClose} />
      <SheetBody>
        <EmptyNotice icon={SlidersHorizontalIcon} description={missingProfileText} bordered={false} />
      </SheetBody>
      <SheetFooter>
        <Button variant="outline" type="button" onClick={onClose}>
          닫기
        </Button>
      </SheetFooter>
    </>
  )
}
