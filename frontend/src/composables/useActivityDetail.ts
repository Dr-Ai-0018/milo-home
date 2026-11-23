import { computed, ref } from 'vue'
import { activitiesApi } from '../api/activities'
import type {
  AutonomousActivityDetail,
  AutonomousAttempt,
  AutonomousFilePage,
  AutonomousPublication,
  AutonomousReceipt,
  AutonomousStopReceipt,
} from '../api/activities'
import { ApiFailure, explain } from '../api/client'
import { observationRemainingMs } from '../utils/activities'
import { createWorkReadJob } from '../utils/workReadJob'
import { usePrivateScope } from './usePrivateScope'
import { usePrivateSession } from './usePrivateSession'

const ATTEMPTS_LIMIT = 20

export function useActivityDetail(activityId: () => string | null) {
  const session = usePrivateSession()
  const scope = usePrivateScope(activityId)

  const detail = ref<AutonomousActivityDetail | null>(null)
  const attempts = ref<AutonomousAttempt[]>([])
  const attemptsNextBefore = ref<number | null>(null)
  const selectedAttemptId = ref<string | null>(null)
  const selectedAttempt = ref<AutonomousAttempt | null>(null)

  const loading = ref(false)
  const loadingOlderAttempts = ref(false)
  const notFound = ref(false)
  const forbidden = ref(false)
  const problem = ref('')
  const attemptsProblem = ref('')

  // 回执、封存文件、公开关联三条独立读取通道：某一条 503 不遮住另外两条。
  const receipt = ref<AutonomousReceipt | null>(null)
  const receiptLoading = ref(false)
  const receiptProblem = ref('')

  const filesPage = ref<AutonomousFilePage | null>(null)
  const filesLoading = ref(false)
  const filesProblem = ref('')

  const publications = ref<AutonomousPublication[] | null>(null)
  const publicationsLoading = ref(false)
  const publicationsProblem = ref('')

  const stopBusy = ref(false)
  const stopReceipt = ref<AutonomousStopReceipt | null>(null)
  const stopProblem = ref('')
  let stopRetry: { attemptId: string; revision: number; key: string } | null = null

  const clockNow = ref(Date.now() / 1000)
  let attemptReceivedAt = 0
  let attemptReceivedClock = 0
  let attemptTimer: ReturnType<typeof setTimeout> | null = null

  function clearAttemptTimer() {
    if (attemptTimer !== null) {
      clearTimeout(attemptTimer)
      attemptTimer = null
    }
  }

  function effectiveAttemptNow(att: AutonomousAttempt | null) {
    const wall = Date.now() / 1000
    if (att && wall < att.observed_at) return wall
    if (!attemptReceivedAt) return wall
    return Math.max(wall, attemptReceivedClock + (performance.now() - attemptReceivedAt) / 1000)
  }

  function armAttemptExpiry(att: AutonomousAttempt) {
    clearAttemptTimer()
    const nowSec = effectiveAttemptNow(att)
    clockNow.value = nowSec
    const ms = observationRemainingMs(att, nowSec)
    if (ms <= 0) return
    attemptTimer = setTimeout(
      () => {
        attemptTimer = null
        if (selectedAttempt.value && selectedAttempt.value.id === att.id) {
          armAttemptExpiry(selectedAttempt.value)
        }
      },
      Math.ceil(Math.min(ms, 24 * 60 * 60 * 1000)),
    )
  }

  function attemptChannel<T>(
    fetcher: (id: string, own: AbortSignal) => Promise<T>,
    setLoading: (value: boolean) => void,
    onSuccess: (value: T) => void,
    setProblem: (value: string) => void,
  ) {
    return createWorkReadJob(async () => {
      const id = selectedAttemptId.value
      if (!id) return
      const current = scope.capture()
      const own = session.signal()
      const active = () => current() && !own.aborted && selectedAttemptId.value === id
      setLoading(true)
      try {
        const value = await fetcher(id, own)
        if (!active()) return
        onSuccess(value)
        setProblem('')
      } catch (error) {
        if (!active()) return
        if (error instanceof ApiFailure && error.status === 401) {
          session.fail(error, own)
          return
        }
        setProblem(explain(error))
      } finally {
        if (active()) setLoading(false)
      }
    })
  }

  const attemptJob = attemptChannel(
    activitiesApi.attempt,
    () => undefined,
    (value) => {
      selectedAttempt.value = value
      attemptReceivedAt = performance.now()
      attemptReceivedClock = Date.now() / 1000
      armAttemptExpiry(value)
    },
    () => undefined,
  )

  const receiptJob = attemptChannel(
    activitiesApi.receipt,
    (value) => {
      receiptLoading.value = value
    },
    (value) => {
      receipt.value = value
    },
    (value) => {
      receiptProblem.value = value
    },
  )

  const filesJob = attemptChannel(
    activitiesApi.files,
    (value) => {
      filesLoading.value = value
    },
    (value) => {
      filesPage.value = value
    },
    (value) => {
      filesProblem.value = value
    },
  )

  const publicationsJob = attemptChannel(
    activitiesApi.publications,
    (value) => {
      publicationsLoading.value = value
    },
    (value) => {
      publications.value = value.publications
    },
    (value) => {
      publicationsProblem.value = value
    },
  )

  function resetAttemptPanels() {
    clearAttemptTimer()
    attemptJob.reset()
    receiptJob.reset()
    filesJob.reset()
    publicationsJob.reset()
    receipt.value = null
    receiptLoading.value = false
    receiptProblem.value = ''
    filesPage.value = null
    filesLoading.value = false
    filesProblem.value = ''
    publications.value = null
    publicationsLoading.value = false
    publicationsProblem.value = ''
    stopBusy.value = false
    stopReceipt.value = null
    stopProblem.value = ''
    stopRetry = null
  }

  function reset() {
    resetAttemptPanels()
    detail.value = null
    attempts.value = []
    attemptsNextBefore.value = null
    selectedAttemptId.value = null
    selectedAttempt.value = null
    loading.value = false
    loadingOlderAttempts.value = false
    notFound.value = false
    forbidden.value = false
    problem.value = ''
    attemptsProblem.value = ''
  }

  async function selectAttempt(attempt: AutonomousAttempt) {
    if (selectedAttemptId.value !== attempt.id) {
      resetAttemptPanels()
      selectedAttemptId.value = attempt.id
    }
    selectedAttempt.value = attempt
    attemptReceivedAt = performance.now()
    attemptReceivedClock = Date.now() / 1000
    armAttemptExpiry(attempt)
    await Promise.all([
      attemptJob.run(true),
      receiptJob.run(true),
      filesJob.run(true),
      publicationsJob.run(true),
    ])
  }

  async function load(verifyFirst = false) {
    const id = activityId()
    if (!id || !session.user.value) return
    const current = scope.capture()
    const own = session.signal()
    const active = () => current() && !own.aborted
    loading.value = true
    notFound.value = false
    forbidden.value = false
    problem.value = ''
    attemptsProblem.value = ''
    try {
      if (verifyFirst) {
        const ok = await session.verify()
        if (!ok || !active()) return
      }
      const item = await activitiesApi.activity(id, own)
      if (!active()) return
      detail.value = item

      try {
        const page = await activitiesApi.attempts(id, ATTEMPTS_LIMIT, null, own)
        if (!active()) return
        attempts.value = page.attempts
        attemptsNextBefore.value = page.next_before
      } catch (err) {
        if (!active()) return
        if (err instanceof ApiFailure && err.status === 401) {
          session.fail(err, own)
          return
        }
        attemptsProblem.value = explain(err)
      }

      const targetAttempt =
        attempts.value.find((a) => a.id === selectedAttemptId.value) ??
        attempts.value[0] ??
        item.latest_attempt ??
        null
      if (targetAttempt) {
        await selectAttempt(targetAttempt)
      } else {
        resetAttemptPanels()
        selectedAttemptId.value = null
        selectedAttempt.value = null
      }
    } catch (error) {
      if (!active()) return
      if (error instanceof ApiFailure && error.status === 401) {
        session.fail(error, own)
        return
      }
      if (error instanceof ApiFailure && error.status === 403) {
        forbidden.value = true
        detail.value = null
        return
      }
      if (error instanceof ApiFailure && error.status === 404) {
        notFound.value = true
        detail.value = null
        return
      }
      problem.value = explain(error)
    } finally {
      if (active()) loading.value = false
    }
  }

  async function loadOlderAttempts() {
    const id = activityId()
    if (!id || loadingOlderAttempts.value || attemptsNextBefore.value === null) return
    const current = scope.capture()
    const own = session.signal()
    loadingOlderAttempts.value = true
    attemptsProblem.value = ''
    try {
      const page = await activitiesApi.attempts(id, ATTEMPTS_LIMIT, attemptsNextBefore.value, own)
      if (!current() || own.aborted) return
      const seen = new Set(attempts.value.map((a) => a.id))
      attempts.value = [...attempts.value, ...page.attempts.filter((a) => !seen.has(a.id))]
      attemptsNextBefore.value = page.next_before
    } catch (error) {
      if (!current() || own.aborted) return
      if (error instanceof ApiFailure && error.status === 401) {
        session.fail(error, own)
        return
      }
      attemptsProblem.value = explain(error)
    } finally {
      if (current() && !own.aborted) loadingOlderAttempts.value = false
    }
  }

  async function stopSelectedAttempt() {
    const att = selectedAttempt.value
    if (!att || stopBusy.value) return
    const current = scope.capture()
    const own = session.signal()
    if (!stopRetry || stopRetry.attemptId !== att.id || stopRetry.revision !== att.revision) {
      stopRetry = { attemptId: att.id, revision: att.revision, key: crypto.randomUUID() }
    }
    stopBusy.value = true
    stopProblem.value = ''
    try {
      const res = await activitiesApi.stopAttempt(
        att.id,
        { expected_revision: att.revision },
        stopRetry.key,
        own,
      )
      if (!current() || own.aborted) return
      stopRetry = null
      stopReceipt.value = res
      const updatedState: AutonomousAttempt['state'] =
        res.state === 'confirmed' ? 'cancelled' : 'stopping'
      const updated: AutonomousAttempt = {
        ...att,
        state: updatedState,
        ended_at: res.state === 'confirmed' ? res.confirmed_at : att.ended_at,
      }
      selectedAttempt.value = updated
      attempts.value = attempts.value.map((item) => (item.id === updated.id ? updated : item))
    } catch (error) {
      if (!current() || own.aborted) return
      if (error instanceof ApiFailure && error.status === 401) {
        session.fail(error, own)
        return
      }
      stopProblem.value = explain(error)
    } finally {
      if (current() && !own.aborted) stopBusy.value = false
    }
  }

  return {
    detail,
    attempts,
    attemptsNextBefore,
    hasMoreAttempts: computed(() => attemptsNextBefore.value !== null),
    selectedAttemptId,
    selectedAttempt,
    loading,
    loadingOlderAttempts,
    notFound,
    forbidden,
    problem,
    attemptsProblem,
    receipt,
    receiptLoading,
    receiptProblem,
    filesPage,
    filesLoading,
    filesProblem,
    publications,
    publicationsLoading,
    publicationsProblem,
    stopBusy,
    stopReceipt,
    stopProblem,
    clockNow,
    load: () => load(false),
    reload: () => load(true),
    selectAttempt,
    loadOlderAttempts,
    retryReceipt: () => receiptJob.run(true),
    retryFiles: () => filesJob.run(true),
    retryPublications: () => publicationsJob.run(true),
    stopSelectedAttempt,
    reset,
  }
}
