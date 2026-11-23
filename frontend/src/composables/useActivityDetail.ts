import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { activitiesApi } from '../api/activities'
import type {
  AutonomousActivityDetail,
  AutonomousAttempt,
  AutonomousFilePage,
  AutonomousPublication,
  AutonomousReceipt,
} from '../api/activities'
import { ApiFailure, explain } from '../api/client'
import { createObservationClock } from '../utils/observation'
import { createWorkReadJob } from '../utils/workReadJob'
import { usePrivateScope } from './usePrivateScope'
import { usePrivateSession } from './usePrivateSession'
import { createActivityStop } from './useActivityStop'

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

  const clock = createObservationClock(() => [selectedAttempt.value])
  const clockNow = clock.now
  const stop = createActivityStop(async () => {
    await attemptJob.run(true)
  })
  let attemptEpoch = 0
  let readTicket = 0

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
      const own = session.activitySignal()
      const epoch = attemptEpoch
      const active = () =>
        current() && !own.aborted && epoch === attemptEpoch && selectedAttemptId.value === id
      setLoading(true)
      try {
        const value = await fetcher(id, own)
        if (!active()) return
        onSuccess(value)
        setProblem('')
      } catch (error) {
        if (!active()) return
        if (session.failActivity(error, own)) return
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
      attempts.value = attempts.value.map((item) => (item.id === value.id ? value : item))
      clock.observe()
    },
    (value) => {
      problem.value = value
    },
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
    attemptEpoch += 1
    clock.reset()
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
    stop.reset()
  }

  function reset() {
    readTicket += 1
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

  function deny() {
    scope.invalidate()
    reset()
    forbidden.value = true
  }

  async function selectAttempt(attempt: AutonomousAttempt) {
    if (selectedAttemptId.value !== attempt.id) {
      resetAttemptPanels()
      selectedAttemptId.value = attempt.id
    }
    selectedAttempt.value = attempt
    clock.observe()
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
    const own = session.activitySignal()
    const ticket = ++readTicket
    const active = () => current() && !own.aborted && ticket === readTicket
    loading.value = true
    notFound.value = false
    forbidden.value = false
    problem.value = ''
    attemptsProblem.value = ''
    try {
      if (verifyFirst) {
        const ok = await session.verify()
        if (current() && session.activityAccess.value === 'denied') {
          deny()
          return
        }
        if (!ok || !active()) return
      }
      if (session.activityAccess.value === 'denied') {
        deny()
        return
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
        if (session.failActivity(err, own)) return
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
      if (session.failActivity(error, own)) return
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
    const own = session.activitySignal()
    const ticket = readTicket
    const active = () => current() && !own.aborted && ticket === readTicket
    loadingOlderAttempts.value = true
    attemptsProblem.value = ''
    try {
      const page = await activitiesApi.attempts(id, ATTEMPTS_LIMIT, attemptsNextBefore.value, own)
      if (!active()) return
      const seen = new Set(attempts.value.map((a) => a.id))
      attempts.value = [...attempts.value, ...page.attempts.filter((a) => !seen.has(a.id))]
      attemptsNextBefore.value = page.next_before
    } catch (error) {
      if (!active() || session.failActivity(error, own)) return
      attemptsProblem.value = explain(error)
    } finally {
      if (active()) loadingOlderAttempts.value = false
    }
  }

  watch(
    session.activityAccess,
    (value) => {
      if (value !== 'denied') return
      deny()
    },
    { flush: 'sync' },
  )
  onBeforeUnmount(() => {
    clock.reset()
    stop.reset()
  })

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
    stopBusy: stop.busy,
    stopReceipt: stop.receipt,
    stopProblem: stop.problem,
    stopPending: stop.pending,
    clockNow,
    load: () => load(false),
    reload: () => load(true),
    selectAttempt,
    loadOlderAttempts,
    retryReceipt: () => receiptJob.run(true),
    retryFiles: () => filesJob.run(true),
    retryPublications: () => publicationsJob.run(true),
    stopSelectedAttempt: () =>
      selectedAttempt.value ? stop.run(selectedAttempt.value) : Promise.resolve(),
    reset,
  }
}
