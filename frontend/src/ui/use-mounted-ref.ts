import { useLayoutEffect, useRef } from 'react'

/** 응답을 기다린 뒤 화면이 아직 떠 있는지 확인한다. */
export function useMountedRef() {
  const mounted = useRef(false)
  useLayoutEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  return mounted
}
