import { createFileRoute } from '@tanstack/react-router'

import { Environment } from '@/features/catalog/environment'

export const Route = createFileRoute('/environment/providers')({
  component: function Screen() {
    return <Environment heading="프로바이더" />
  },
})
