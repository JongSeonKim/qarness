import { Link } from '@tanstack/react-router'
import { ChevronRightIcon } from 'lucide-react'
import { type MouseEvent, useRef, useState } from 'react'

import type { EnvironmentView, SavedProfile, UnsetProfile } from '@/api/schema.gen'
import { effortName, profileStatus, providerLabels } from '@/domain/environment'
import { connectionNoticeId, useEnvironment } from '@/domain/environment-context'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { Input } from '@/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import { EnvironmentFrame } from './environment-frame'
import { missingProfileSheet } from './missing-profile'
import { ProfileEditor } from './profile-editor'
import { profileEditLabel, profileLabel } from './profile-label'
import { ProviderMark } from './provider-sheet'
import { SettingsSheet } from './settings-sheet'
import { sheetState, useSheetRoute } from './sheet-route'

type Profile = SavedProfile | UnsetProfile

const order = { tc_default: 0, review_default: 1, custom: 2 }
const defaultUse = {
  tc_default: '프로필을 따로 고르지 않은 TC 실행에 씁니다.',
  review_default: '프로필을 따로 고르지 않은 AI 검토에 씁니다.',
}

function matches(profile: Profile, query: string) {
  const value = profile.value
  return [profileLabel(profile), value?.model, value && providerLabels[value.provider], value?.memo].some((text) =>
    text?.toLocaleLowerCase('ko').includes(query),
  )
}

export function ProfilesPage({ selected }: { selected?: string }) {
  return (
    <EnvironmentFrame heading="Agent 프로필">{(view) => <Profiles view={view} selected={selected} />}</EnvironmentFrame>
  )
}

function Profiles({ view, selected }: { view: EnvironmentView; selected?: string }) {
  const { disconnected } = useEnvironment()
  const [query, setQuery] = useState('')
  const needle = query.trim().toLocaleLowerCase('ko')
  const visible = view.profiles
    .filter((profile) => matches(profile, needle))
    .sort((left, right) => order[left.kind] - order[right.kind])
  const showUsage = visible.some((profile) => profile.kind !== 'custom' || profile.value.memo.trim())

  // 끊긴 동안에는 편집으로 가는 바로가기를 막는다.
  function guard(event: MouseEvent) {
    if (!disconnected) return
    event.preventDefault()
    document.getElementById(connectionNoticeId)?.focus()
  }
  const locked = {
    'aria-disabled': disconnected ? true : undefined,
    'aria-describedby': disconnected ? connectionNoticeId : undefined,
    onClick: guard,
    state: sheetState,
    resetScroll: false,
  }

  return (
    <>
      {view.connection !== 'connected' && (
        <p className="text-muted-foreground text-xs leading-4">실행 환경 연결 필요</p>
      )}
      <label className="max-w-80">
        <span>프로필 검색</span>
        <Input id="profile-search" type="search" value={query} onChange={(event) => setQuery(event.target.value)} />
      </label>
      {visible.length === 0 ? (
        <p role="status" className="text-muted-foreground text-sm leading-5">
          검색 결과가 없습니다
        </p>
      ) : (
        <div className="bg-card overflow-hidden rounded-[14px] border">
          <Table aria-label="내 Agent 프로필">
            <TableHeader>
              <TableRow>
                <TableHead>프로필</TableHead>
                <TableHead>모델 및 런타임</TableHead>
                {showUsage && <TableHead>사용 시점</TableHead>}
              </TableRow>
            </TableHeader>
            <TableBody>
              {visible.map((profile) => {
                const value = profile.value
                const status = profileStatus(view, profile)
                return (
                  <TableRow key={profile.profileId}>
                    <TableCell className="whitespace-normal">
                      <Link
                        id={`profile-row-${profile.profileId}`}
                        to="/environment/profiles"
                        search={{ profile: profile.profileId }}
                        aria-label={profileEditLabel(profile)}
                        className="text-link flex min-h-8 items-center gap-2"
                        {...locked}
                      >
                        <ProviderMark provider={value?.provider ?? null} />
                        {profile.kind === 'custom' ? (
                          <strong className="min-w-0 [overflow-wrap:anywhere]">{profileLabel(profile)}</strong>
                        ) : (
                          <>
                            <Badge>{profileLabel(profile)}</Badge>
                            <ChevronRightIcon aria-hidden="true" className="size-3.5 shrink-0" />
                          </>
                        )}
                      </Link>
                    </TableCell>
                    <TableCell className="whitespace-normal">
                      {value ? (
                        <>
                          <strong className="[overflow-wrap:anywhere]">{value.model}</strong>
                          <div className="text-muted-foreground text-xs leading-4">
                            {providerLabels[value.provider]} · {effortName(value.reasoningEffort)}
                          </div>
                        </>
                      ) : (
                        '—'
                      )}
                      {status && <div className="text-muted-foreground text-xs leading-4">{status}</div>}
                    </TableCell>
                    {showUsage && (
                      <TableCell className="whitespace-normal">
                        <span className="line-clamp-2 [overflow-wrap:anywhere] whitespace-pre-line">
                          {profile.kind === 'custom' ? profile.value.memo.trim() || '—' : defaultUse[profile.kind]}
                        </span>
                      </TableCell>
                    )}
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </div>
      )}
      <div>
        <Button asChild variant="ghost" className="text-foreground no-underline hover:no-underline">
          <Link id="profile-new" to="/environment/profiles" search={{ profile: 'new' }} {...locked}>
            + 새 프로필
          </Link>
        </Button>
      </div>
      <ProfileSheet view={view} selected={selected} />
    </>
  )
}

function ProfileSheet({ view, selected }: { view: EnvironmentView; selected?: string }) {
  const route = useSheetRoute('/environment/profiles')
  // 닫히는 동안에도 마지막으로 연 내용을 둔다.
  const [shown, setShown] = useState(selected)
  if (selected && selected !== shown) setShown(selected)
  const found = view.profiles.find((profile) => profile.profileId === shown)
  // 다른 곳에서 지운 프로필은 저장하지 않은 입력이 남아 있을 수 있어 마지막 값을 붙들어 둔다.
  const [last, setLast] = useState(found)
  if (found && found !== last) setLast(found)
  const profile = found ?? (last?.profileId === shown ? last : undefined)
  // 저장 시각은 응답에 없어 이 화면에서 저장한 때를 적는다.
  const [savedAt, setSavedAt] = useState<Record<string, string>>({})
  const [created, setCreated] = useState<string | null>(null)
  // 새로 만든 직후의 초점은 한 번만 옮긴다. 닫았다가 다시 열면 시트 제목에 둔다.
  if (!selected && created !== null) setCreated(null)
  const sending = useRef(false)

  return (
    <SettingsSheet
      open={!!selected}
      onClose={() => {
        if (!sending.current) route.close()
      }}
      returnFocusId={shown === 'new' ? 'profile-new' : `profile-row-${shown}`}
      fallbackFocusId="profile-search"
    >
      {shown === 'new' || profile ? (
        <ProfileEditor
          key={shown}
          view={view}
          profile={shown === 'new' ? undefined : profile}
          gone={shown !== 'new' && !found}
          savedAt={shown ? savedAt[shown] : undefined}
          focusStatus={created === shown}
          onSending={(value) => {
            sending.current = value
          }}
          route={route}
          onSaved={(profileId) => {
            setSavedAt((current) => ({ ...current, [profileId]: new Date().toISOString() }))
            if (shown !== 'new') return
            setCreated(profileId)
            route.replace({ profile: profileId })
          }}
        />
      ) : (
        missingProfileSheet(() => route.close())
      )}
    </SettingsSheet>
  )
}
