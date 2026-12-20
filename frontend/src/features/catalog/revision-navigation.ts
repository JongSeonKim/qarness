import { useNavigate } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'

import { mainScrollSelector } from '@/ui/main-scroll'

import type { CatalogKind } from './catalog-notice'

interface RevisionTransition {
  focus: boolean
  scrollTop: number
  userScrolled: boolean
  cleanup: () => void
}

export interface RevisionTransitionRef {
  current: RevisionTransition | null
}

function beginRevisionTransition(revisionTransitionRef: RevisionTransitionRef) {
  revisionTransitionRef.current?.cleanup()
  const main = document.querySelector<HTMLElement>(mainScrollSelector)
  const transition: RevisionTransition = {
    focus: true,
    scrollTop: main?.scrollTop ?? 0,
    userScrolled: false,
    cleanup: () => undefined,
  }
  if (main) {
    const markScrolled = () => {
      transition.userScrolled = true
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (!['ArrowDown', 'ArrowUp', 'PageDown', 'PageUp', 'Home', 'End', ' '].includes(event.key)) return
      const target = event.target
      if (
        target instanceof Element &&
        target.closest('button, a, input, textarea, select, [role="combobox"], [role="listbox"], [role="option"]')
      ) {
        return
      }
      markScrolled()
    }
    main.addEventListener('wheel', markScrolled, { passive: true })
    main.addEventListener('touchmove', markScrolled, { passive: true })
    window.addEventListener('keydown', onKeyDown)
    transition.cleanup = () => {
      main.removeEventListener('wheel', markScrolled)
      main.removeEventListener('touchmove', markScrolled)
      window.removeEventListener('keydown', onKeyDown)
    }
  }
  revisionTransitionRef.current = transition
}

export function clearRevisionTransition(revisionTransitionRef: RevisionTransitionRef) {
  const transition = revisionTransitionRef.current
  if (!transition) return
  transition.cleanup()
  revisionTransitionRef.current = null
}

function finishRevisionTransition(
  revisionTransitionRef: RevisionTransitionRef,
  revisionSelectRef: { current: HTMLButtonElement | null },
) {
  const transition = revisionTransitionRef.current
  if (!transition) return
  revisionTransitionRef.current = null
  transition.cleanup()
  const active = document.activeElement
  if (transition.focus && (!active || active === document.body || active === document.documentElement)) {
    const target = revisionSelectRef.current
    window.setTimeout(() => {
      if (!target?.isConnected) return
      const current = document.activeElement
      if (!current || current === document.body || current === document.documentElement) {
        target.focus({ preventScroll: true })
      }
    }, 0)
  }
  if (!transition.userScrolled) {
    const main = document.querySelector<HTMLElement>(mainScrollSelector)
    if (main) main.scrollTop = transition.scrollTop
  }
}

export function useRevisionTransition() {
  const revisionTransitionRef = useRef<RevisionTransition | null>(null)
  useEffect(
    () => () => {
      clearRevisionTransition(revisionTransitionRef)
    },
    [],
  )
  return revisionTransitionRef
}

export function useDetailNavigation(
  kind: CatalogKind,
  definition: { id: string; revision: number },
  revisionExplicit: boolean,
  revisionTransitionRef: RevisionTransitionRef,
) {
  const itemId = definition.id
  const navigate = useNavigate()
  function selectRevision(revision: number) {
    if (kind === 'tc') {
      void navigate({
        to: '/tcs/$caseId',
        params: { caseId: itemId },
        search: (previous) => ({ ...previous, rev: revision }),
        resetScroll: false,
      })
    } else {
      void navigate({
        to: '/tools/$toolId',
        params: { toolId: itemId },
        search: (previous) => ({ ...previous, rev: revision }),
        resetScroll: false,
      })
    }
  }
  function selectCompare(from: number, to: number) {
    if (kind === 'tc') {
      void navigate({
        to: '/tcs/$caseId',
        params: { caseId: itemId },
        search: (previous) => ({ ...previous, from, to }),
        replace: true,
        resetScroll: false,
      })
    } else {
      void navigate({
        to: '/tools/$toolId',
        params: { toolId: itemId },
        search: (previous) => ({ ...previous, from, to }),
        replace: true,
        resetScroll: false,
      })
    }
  }

  const revisionSelect = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    finishRevisionTransition(revisionTransitionRef, revisionSelect)
  }, [revisionSelect, revisionTransitionRef])

  function chooseRevision(next: number) {
    if (next === definition.revision && revisionExplicit) return
    beginRevisionTransition(revisionTransitionRef)
    selectRevision(next)
  }

  return { revisionSelect, chooseRevision, selectCompare }
}
