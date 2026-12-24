import { createFileRoute } from '@tanstack/react-router'

import { Environment } from '@/features/catalog/environment'

export const Route = createFileRoute('/environment/profiles')({
  component: function Screen() {
    return <Environment heading="Agent 프로필" />
  },
})
