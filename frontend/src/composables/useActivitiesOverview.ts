import { computed, ref } from 'vue'
import { activitiesApi } from '../api/activities'
import type {
  AutonomousActivity,
  AutonomousAttempt,
  AutonomousOverview,
  AutonomousStopReceipt,
} from '../api/activities'
import { ApiFailure, explain } from '../api/client'
import { observationRemainingMs } from '../utils/activities'
import { usePrivateSession } from './usePrivateSession'

const PAGE_LIMIT = 20

export type OverviewAccessState = 'checking' | 'ready' | 'forbidden' | 'legacy' | 'unavailable'

// 自主活动总览与列表的内存状态：不写浏览器持久存储，退出/换号/撤权立即清零并作废迟到响应。
const session = usePrivateSession()
const overview = ref<AutonomousOverview | null>(null)
const activities = ref<AutonomousActivity[]>([])
const nextBefore = ref<number | null>(null)
const accessState = ref<OverviewAccessState>('checking')
const loadedOnce = ref(false)
const loading = ref(false)
const loadingOlder = ref(false)
const problem = ref('')
const listProblem = ref('')
const olderProblem = ref('')

// 控制动作：暂停/恢复后续安排 与 停下当前尝试 严格分开，各自保幂等键与反馈。
const controlBusy = ref(false)
const controlNotice = ref('')
const controlProblem = ref('')
let controlRetry: { action: 'pause' | 'resume'; revision: number; key: string } | null = null

const stopBusy = ref(false)
const stopReceipt = ref<AutonomousStopReceipt | null>(null)
const stopProblem = ref('')
let stopRetry: { attemptId: string; revision: number; key: string } | null = null

// 返回焦点记忆：从详情回列表时把焦点落回刚看过的活动。
const returnTargetId = ref<string | null>(null)
const returningFromDetail = ref(false)

// 独立观察时钟：支持顶层 overview、service 与 current_attempt 分别按各自 expires_at 到期降级。
const clockNow = ref(Date.now() / 1000)
let receivedAt = 0
let receivedClock = 0
let expiryTimer: ReturnType<typeof setTimeout> | null = null
let readTicket = 0
let olderTicket = 0
let reqController: AbortController | null = null

function clearTimer() {
  if (expiryTimer !== null) {
    clearTimeout(expiryTimer)
    expiryTimer = null
  }
}

function reset() {
  reqController?.abort()
  reqController = null
  clearTimer()
  readTicket += 1
  olderTicket += 1
  overview.value = null
  activities.value = []
  nextBefore.value = null
  accessState.value = 'checking'
  loadedOnce.value = false
  loading.value = false
  loadingOlder.value = false
  problem.value = ''
  listProblem.value = ''
  olderProblem.value = ''
  controlBusy.value = false
  controlNotice.value = ''
  controlProblem.value = ''
  controlRetry = null
  stopBusy.value = false
  stopReceipt.value = null
  stopProblem.value = ''
  stopRetry = null
  returnTargetId.value = null
  returningFromDetail.value = false
  receivedAt = 0
  receivedClock = 0
}

session.onClear(reset)

function effectiveNow(view: AutonomousOverview | null) {
  const wall = Date.now() / 1000
  if (view && wall < view.observed_at) return wall
  if (!receivedAt) return wall
  return Math.max(wall, receivedClock + (performance.now() - receivedAt) / 1000)
}

function armExpiries(view: AutonomousOverview, myTicket: number) {
  clearTimer()
  const nowSec = effectiveNow(view)
  clockNow.value = nowSec
  const waits = [
    observationRemainingMs(view, nowSec),
    observationRemainingMs(view.service, nowSec),
    observationRemainingMs(view.current_attempt, nowSec),
  ].filter((ms) => ms > 0)
  if (!waits.length) return
  const waitMs = Math.min(...waits, 24 * 60 * 60 * 1000)
  expiryTimer = setTimeout(() => {
    expiryTimer = null
    if (overview.value && myTicket === readTicket) armExpiries(overview.value, myTicket)
  }, Math.ceil(waitMs))
}

async function fetchOverviewAndList(verifyFirst: boolean) {
  if (!session.user.value) return
  const own = session.signal()
  reqController?.abort()
  const local = new AbortController()
  reqController = local
  const combined = AbortSignal.any([own, local.signal])
  const myTicket = ++readTicket
  const active = () => !own.aborted && !local.signal.aborted && myTicket === readTicket

  loading.value = true
  problem.value = ''
  listProblem.value = ''
  olderProblem.value = ''
  try {
    if (verifyFirst) {
      const ok = await session.verify()
      if (!ok || !active()) return
    }
    const ov = await activitiesApi.overview(combined)
    if (!active()) return
    // 如果账号刚刚在确认身份中被标为无权，迟到或旧快照绝不覆盖。
    if (session.activityAccess.value === 'denied') {
      accessState.value = 'forbidden'
      overview.value = null
      activities.value = []
      loadedOnce.value = true
      return
    }
    overview.value = ov
    receivedAt = performance.now()
    receivedClock = Date.now() / 1000
    armExpiries(ov, myTicket)
    accessState.value = 'ready'
    loadedOnce.value = true
    problem.value = ''

    try {
      const page = await activitiesApi.activities(PAGE_LIMIT, null, combined)
      if (!active()) return
      activities.value = page.activities
      nextBefore.value = page.next_before
      listProblem.value = ''
    } catch (listError) {
      if (!active()) return
      if (listError instanceof ApiFailure && listError.status === 401) {
        session.fail(listError, own)
        return
      }
      if (listError instanceof ApiFailure && listError.status === 403) {
        clearTimer()
        overview.value = null
        activities.value = []
        accessState.value = 'forbidden'
        return
      }
      listProblem.value = explain(listError)
    }
  } catch (error) {
    if (!active()) return
    if (error instanceof ApiFailure && error.status === 401) {
      session.fail(error, own)
      return
    }
    if (error instanceof ApiFailure && error.status === 403) {
      clearTimer()
      overview.value = null
      activities.value = []
      nextBefore.value = null
      accessState.value = 'forbidden'
      loadedOnce.value = true
      problem.value = ''
      return
    }
    if (error instanceof ApiFailure && error.status === 404) {
      clearTimer()
      overview.value = null
      activities.value = []
      nextBefore.value = null
      accessState.value = 'legacy'
      loadedOnce.value = true
      problem.value = ''
      return
    }
    clockNow.value = effectiveNow(overview.value)
    loadedOnce.value = true
    if (!overview.value) accessState.value = 'unavailable'
    problem.value = overview.value
      ? `这次没能核对最新情况（${explain(error)}），下方保留上次读到的记录。`
      : explain(error)
  } finally {
    if (reqController === local) reqController = null
    if (myTicket === readTicket) loading.value = false
  }
}

async function loadOlder() {
  if (loadingOlder.value || loading.value || nextBefore.value === null) return
  const own = session.signal()
  const myTicket = ++olderTicket
  const active = () => !own.aborted && myTicket === olderTicket
  loadingOlder.value = true
  olderProblem.value = ''
  try {
    const page = await activitiesApi.activities(PAGE_LIMIT, nextBefore.value, own)
    if (!active()) return
    const seen = new Set(activities.value.map((item) => item.id))
    const merged = page.activities.filter((item) => !seen.has(item.id))
    activities.value = [...activities.value, ...merged]
    nextBefore.value = page.next_before
  } catch (error) {
    if (!active()) return
    if (error instanceof ApiFailure && error.status === 401) {
      session.fail(error, own)
      return
    }
    olderProblem.value = explain(error)
  } finally {
    if (myTicket === olderTicket) loadingOlder.value = false
  }
}

async function setFuturePaused(action: 'pause' | 'resume') {
  const policy = overview.value?.policy
  if (!policy || controlBusy.value) return
  const own = session.signal()
  if (
    !controlRetry ||
    controlRetry.action !== action ||
    controlRetry.revision !== policy.revision
  ) {
    controlRetry = { action, revision: policy.revision, key: crypto.randomUUID() }
  }
  controlBusy.value = true
  controlProblem.value = ''
  controlNotice.value = ''
  try {
    const receipt = await activitiesApi.control(
      { action, expected_revision: policy.revision },
      controlRetry.key,
      own,
    )
    if (own.aborted) return
    controlRetry = null
    if (overview.value?.policy) {
      overview.value = {
        ...overview.value,
        policy: {
          ...overview.value.policy,
          revision: receipt.policy_revision,
          starts_paused: receipt.starts_paused,
          updated_at: receipt.applied_at,
        },
        readiness: receipt.starts_paused
          ? { state: 'blocked', reason: 'paused' }
          : overview.value.readiness.reason === 'paused'
            ? { state: 'waiting', reason: 'no_opportunity' }
            : overview.value.readiness,
      }
    }
    controlNotice.value = receipt.starts_paused
      ? '已暂停以后的自主安排；正在进行的这一轮不会被硬打断，书信与交办不受影响。'
      : '已恢复以后的自主安排；有到期机会时会按作息与额度正常衔接。'
  } catch (error) {
    if (own.aborted) return
    if (error instanceof ApiFailure && error.status === 401) {
      session.fail(error, own)
      return
    }
    controlProblem.value = explain(error)
  } finally {
    if (!own.aborted) controlBusy.value = false
  }
}

async function stopCurrentAttempt(attempt: AutonomousAttempt) {
  if (stopBusy.value) return
  const own = session.signal()
  if (!stopRetry || stopRetry.attemptId !== attempt.id || stopRetry.revision !== attempt.revision) {
    stopRetry = { attemptId: attempt.id, revision: attempt.revision, key: crypto.randomUUID() }
  }
  stopBusy.value = true
  stopProblem.value = ''
  try {
    const receipt = await activitiesApi.stopAttempt(
      attempt.id,
      { expected_revision: attempt.revision },
      stopRetry.key,
      own,
    )
    if (own.aborted) return
    stopRetry = null
    stopReceipt.value = receipt
    if (overview.value?.current_attempt?.id === attempt.id) {
      if (receipt.state === 'confirmed') {
        overview.value = {
          ...overview.value,
          current_attempt: null,
        }
      } else {
        overview.value = {
          ...overview.value,
          current_attempt: {
            ...overview.value.current_attempt,
            state: 'stopping',
          },
        }
      }
    }
  } catch (error) {
    if (own.aborted) return
    if (error instanceof ApiFailure && error.status === 401) {
      session.fail(error, own)
      return
    }
    stopProblem.value = explain(error)
  } finally {
    if (!own.aborted) stopBusy.value = false
  }
}

function markOpened(id: string) {
  returnTargetId.value = id
  returningFromDetail.value = true
}

function clearReturnFlag() {
  returningFromDetail.value = false
}

export function useActivitiesOverview() {
  return {
    overview,
    activities,
    nextBefore,
    accessState,
    loadedOnce,
    loading,
    loadingOlder,
    problem,
    listProblem,
    olderProblem,
    clockNow,
    controlBusy,
    controlNotice,
    controlProblem,
    stopBusy,
    stopReceipt,
    stopProblem,
    returnTargetId,
    returningFromDetail,
    hasMore: computed(() => nextBefore.value !== null),
    load: () => fetchOverviewAndList(false),
    reload: () => fetchOverviewAndList(true),
    loadOlder,
    setFuturePaused,
    stopCurrentAttempt,
    markOpened,
    clearReturnFlag,
    reset,
  }
}
