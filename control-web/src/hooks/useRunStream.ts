import { useEffect, useRef, useState } from 'react'
import type { LiveData } from '../RunMonitor'
import type { RunState } from '../types'
import type { Api } from '../lib/apiClient'

type LiveDelta = LiveData & {
  incremental?: boolean
  next_seq?: string | number
  captured_delta?: LiveData['captured']
  candidates_delta?: LiveData['candidates']
}

const FEED_LIMIT = 400
const CANDIDATE_LIMIT = 200

/**
 * Merge by id, but never collapse rows that have none.
 *
 * A Map keyed by `item.id` folds every id-less row into one entry, silently
 * losing feed items. Identical payloads still dedupe; distinct ones survive.
 */
const keyed = <T extends { id?: string }>(items: T[]) =>
  Array.from(new Map(items.map(item => [item.id ?? JSON.stringify(item), item])).values())

export function mergeLive(previous: LiveData | null, incoming: LiveDelta): LiveData {
  if (!incoming.incremental || incoming.next_seq === undefined) return incoming
  const base = previous && previous.run_id === incoming.run_id ? previous : null
  return {
    ...incoming,
    captured: keyed([...(base?.captured || []), ...(incoming.captured_delta || [])]).slice(-FEED_LIMIT),
    candidates: keyed([...(base?.candidates || []), ...(incoming.candidates_delta || [])]).slice(-CANDIDATE_LIMIT)
  }
}

/**
 * The single owner of run status and live data.
 *
 * Only this hook polls. Pages read the snapshot it publishes, so a 2s poll can
 * never re-render the rule form the operator is typing into. When the tab is
 * hidden the interval backs off to 6s and the cursor keeps the payload small.
 */
export function useRunStream(api: Api, enabled: boolean) {
  const [runState, setRunState] = useState<RunState | null>(null)
  const [liveData, setLiveData] = useState<LiveData | null>(null)
  const [liveError, setLiveError] = useState('')
  // Bumped by the review workbench. A terminal run stops polling, so without
  // this signal the monitor page would keep showing the pre-review snapshot.
  const [refreshTick, setRefreshTick] = useState(0)
  const appliedTick = useRef(0)
  const cursor = useRef<string | number>(0)
  const liveRunId = useRef<string | null>(null)

  useEffect(() => {
    if (!enabled) return
    let cancelled = false
    api<RunState | null>('/api/tasks/latest')
      .then(value => { if (!cancelled && value) setRunState(value) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [api, enabled])

  useEffect(() => {
    if (!runState) return
    const runId = runState.run_id
    const forced = appliedTick.current !== refreshTick
    appliedTick.current = refreshTick
    if (forced || liveRunId.current !== runId) {
      liveRunId.current = runId
      // A forced refresh must drop the cursor: an incremental delta would
      // append to rows the operator just removed in the review workbench.
      cursor.current = 0
      setLiveData(null)
    }
    const running = ['queued', 'running'].includes(runState.status)
    let cancelled = false
    let pending = false
    let timer: ReturnType<typeof setTimeout> | null = null

    const tick = async () => {
      if (pending || cancelled) return
      pending = true
      try {
        const body: Record<string, unknown> = { run_id: runId }
        if (cursor.current) body.since_seq = cursor.current
        const [status, live] = await Promise.all([
          running ? api<RunState>('/api/tasks/status', { run_id: runId }) : Promise.resolve(null),
          api<LiveDelta>('/api/tasks/live', body)
        ])
        if (cancelled) return
        if (live) {
          if (typeof live.next_seq === 'string' || typeof live.next_seq === 'number') {
            cursor.current = live.next_seq
          }
          // mergeLive replaces everything when the response is a full snapshot,
          // which is what a forced refresh requests.
          setLiveData(previous => mergeLive(previous, live))
        }
        if (status) setRunState(status)
        setLiveError('')
      } catch (error) {
        if (!cancelled) setLiveError((error as Error).message)
      } finally {
        pending = false
      }
    }

    const schedule = () => {
      // Terminal runs get their final snapshot and then stop. A completed run
      // must not keep projecting the whole database every two seconds.
      if (!running) return
      // visibilityState, not document.hidden: hidden is true in non-visual
      // DOM environments (tests) where the page is actually being observed.
      const delay = document.visibilityState === 'hidden' ? 6000 : 2000
      timer = setTimeout(() => {
        void tick().then(() => { if (!cancelled) schedule() })
      }, delay)
    }

    void tick().then(() => { if (!cancelled) schedule() })
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [api, runState?.run_id, runState?.status, refreshTick])

  const running = !!runState && ['queued', 'running'].includes(runState.status)
  const refresh = () => setRefreshTick(value => value + 1)
  return { runState, setRunState, liveData, liveError, running, refresh }
}
