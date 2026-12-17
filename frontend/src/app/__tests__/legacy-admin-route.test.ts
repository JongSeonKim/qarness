import { isRedirect } from '@tanstack/react-router'
import { expect, test } from 'vitest'

import { redirectLegacy } from '@/app/legacy-admin-route'

// qarness-bmad@e7054a0: E05 web_settings_navigation, web_environment_navigation.
const cases: [string, string | null][] = [
  ['/settings', '/account'],
  ['/settings/account?tab=password#author-key', '/account?tab=password#author-key'],
  ['/settings/projects', '/admin/projects'],
  ['/settings/projects/new?from=home#name', '/admin/projects/new?from=home#name'],
  ['/settings/projects/qa_1-2?tab=sut&target=web#targets', '/admin/projects/qa_1-2?tab=sut&target=web#targets'],
  ['/settings/users?route=//other.example.org&status=active#list', '/admin/users?status=active#list'],
  ['/settings/permissions', '/admin/permissions'],
  ['/settings/audit?event=login#events', '/admin/audit?event=login#events'],
  ['/settings/system', '/admin/system'],
  ['/account', null],
  ['/admin/projects/new', null],
  ['/admin/users', null],
  ['/settings/help', null],
  ['/settings/help/private', null],
  ['/settings/unknown', null],
  ['/settings/projects/a/b', null],
  ['/settings/projects/a%2Fb', null],
  ['/settings/users/more', null],
  ['/api/settings/account', null],
  ['//other.example.org/settings/users', null],
  ['/settings/daemon', '/environment'],
  ['/settings/daemon?tab=overview#release-notes', '/environment#release-notes'],
  ['/settings/daemon?tab=unknown', '/environment'],
  ['/settings/daemon?tab=providers', '/environment/providers'],
  [
    '/settings/daemon?tab=providers&provider=codex#provider-details-codex',
    '/environment/providers?provider=codex#provider-details-codex',
  ],
  ['/settings/daemon?tab=profiles', '/environment/profiles'],
  [
    '/settings/daemon?profile=03030303-0303-4303-8303-030303030303&tab=profiles#profile-effort-toggle',
    '/environment/profiles?profile=03030303-0303-4303-8303-030303030303#profile-effort-toggle',
  ],
  ['/settings/daemon?tab=config&profile=new', '/environment/profiles?profile=new'],
  ['/settings/daemon-defaults', '/environment/profiles'],
  ['/settings/daemon-defaults?tab=providers&profile=new#profile-new', '/environment/profiles?profile=new#profile-new'],
  [
    '/settings/daemon?route=https://other.example.org&tab=providers&provider=claude',
    '/environment/providers?provider=claude',
  ],
  ['/settings/daemon?tab=//other.example.org', '/environment'],
  ['/environment', null],
  ['/environment/providers?provider=claude', null],
  ['/environment/profiles?profile=new', null],
  ['/settings/daemon/other', null],
  ['/settings/daemon-defaults-extra', null],
  ['/settings/help#s-install', null],
  ['/api/v1/console/me/daemon', null],
]

test.each(cases)('이전 설정 주소 %s의 현재 주소는 %s이다', (old, expected) => {
  try {
    redirectLegacy(old)
    expect(expected).toBeNull()
  } catch (error) {
    if (!isRedirect(error)) throw error
    expect(error.options).toMatchObject({ href: expected, reloadDocument: true, replace: true })
  }
})
