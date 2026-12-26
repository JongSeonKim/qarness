import { createRootRoute, Link } from '@tanstack/react-router'
import { Inbox } from 'lucide-react'

import { Root } from '@/app/root'
import { Button } from '@/ui/button'
import { EmptyNotice } from '@/ui/empty-notice'

export const Route = createRootRoute({
  component: Root,
  notFoundComponent: function NotFound() {
    return (
      <EmptyNotice
        icon={Inbox}
        title="페이지를 찾을 수 없습니다"
        bordered={false}
        action={
          <Button asChild className="no-underline hover:no-underline">
            <Link to="/">홈으로</Link>
          </Button>
        }
      />
    )
  },
})
