import { createFileRoute } from '@tanstack/react-router'

import { HelpPage } from '@/app/help'

export const Route = createFileRoute('/settings/help')({
  component: function HelpRoute() {
    return <HelpPage layout="app" />
  },
})
