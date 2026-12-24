import { createFileRoute } from '@tanstack/react-router'

import { EnvironmentPage } from '@/features/daemon/environment-page'

export const Route = createFileRoute('/environment/')({ component: EnvironmentPage })
