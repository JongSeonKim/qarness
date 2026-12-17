import { createFileRoute } from '@tanstack/react-router'

import { HelpContent } from '@/app/help'

export const Route = createFileRoute('/settings/help')({ component: HelpContent })
