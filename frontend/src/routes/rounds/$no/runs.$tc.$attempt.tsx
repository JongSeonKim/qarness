import { createFileRoute } from '@tanstack/react-router'

import { type RunTab, runTabs } from '@/features/rounds/run-route'

// 화면은 상위의 회차 상세가 그린다. 여기서는 주소의 탭만 검사한다.
export const Route = createFileRoute('/rounds/$no/runs/$tc/$attempt')({
  validateSearch: (input: Record<string, unknown>): { tab?: RunTab } => ({
    tab: runTabs.find((tab) => tab.id === input.tab)?.id,
  }),
})
