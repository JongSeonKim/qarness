import { createFileRoute, useLocation, useParams } from '@tanstack/react-router'

import { RoundScreen } from '@/app/round-screen'
import { RoundDetail } from '@/features/rounds/list'
import { roundSearch } from '@/features/rounds/search'
export const Route = createFileRoute('/rounds/$no')({
  validateSearch: roundSearch,
  component: function Screen() {
    const { no } = Route.useParams()
    const { q } = Route.useSearch()
    const id = useLocation({ select: (location) => location.state.roundId })
    // 하위 주소(실행 상세)를 열어도 회차 화면을 그대로 두고 그 안에서 연다.
    const run = !!useParams({ strict: false, select: (params) => params.attempt })
    return <RoundScreen>{(scope) => <RoundDetail {...scope} no={no} id={id} q={q} run={run} />}</RoundScreen>
  },
})
