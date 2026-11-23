import { computed, ref, watch } from 'vue'
import { activitiesApi } from '../api/activities'
import type { AutonomousActivity, AutonomousOverview } from '../api/activities'
import { ApiFailure, explain } from '../api/client'
import { createObservationClock } from '../utils/observation'
import { createActivityStop } from './useActivityStop'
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
const controlPending = ref<'pause' | 'resume' | null>(null)

const stop = createActivityStop(() => fetchOverviewAndList(false, true))

// 返回焦点记忆：从详情回列表时把焦点落回刚看过的活动。
const returnTargetId = ref<string | null>(null)
const returningFromDetail = ref(false)

// 独立观察时钟：支持顶层 overview、service 与 current_attempt 分别按各自 expires_at 到期降级。
const clock = createObservationClock(() => [
  overview.value,
  overview.value?.service,
  overview.value?.current_attempt,
])
const clockNow = clock.now
let readTicket = 0
let olderTicket = 0
let reqController: AbortController | null = null

function reset() {
  reqController?.abort()
  reqController = null
  clock.reset()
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
  controlPending.value = null
  stop.reset()
  returnTargetId.value = null
  returningFromDetail.value = false
}

session.onClear(reset)
function deny() {
  reset()
  accessState.value = 'forbidden'
  loadedOnce.value = true
}
watch(
  session.activityAccess,
  (value) => {
    if (value !== 'denied') return
    deny()
  },
  { flush: 'sync' },
)

async function fetchOverviewAndList(verifyFirst: boolean, preservePages = false) {
  if (!session.user.value) return
  const own = session.activitySignal()
  reqController?.abort()
  const local = new AbortController()
  reqController = local
  const combined = AbortSignal.any([own, local.signal])
  const myTicket = ++readTicket
  const keepPages = preservePages && !listProblem.value
  olderTicket += 1
  loadingOlder.value = false
  const active = () => !own.aborted && !local.signal.aborted && myTicket === readTicket

  loading.value = true
  problem.value = ''
  listProblem.value = ''
  olderProblem.value = ''
  try {
    if (verifyFirst) {
      const ok = await session.verify()
      if (myTicket === readTicket && session.activityAccess.value === 'denied') {
        deny()
        return
      }
      if (!ok || !active()) return
    }
    if (session.activityAccess.value === 'denied') {
      deny()
      return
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
    clock.observe()
    accessState.value = 'ready'
    loadedOnce.value = true
    problem.value = ''
    if (keepPages) return

    try {
      const page = await activitiesApi.activities(PAGE_LIMIT, null, combined)
      if (!active()) return
      activities.value = page.activities
      nextBefore.value = page.next_before
      listProblem.value = ''
    } catch (listError) {
      if (!active()) return
      if (session.failActivity(listError, own)) return
      listProblem.value = explain(listError)
    }
  } catch (error) {
    if (!active()) return
    if (session.failActivity(error, own)) return
    if (error instanceof ApiFailure && error.status === 404) {
      clock.reset()
      overview.value = null
      activities.value = []
      nextBefore.value = null
      accessState.value = 'legacy'
      loadedOnce.value = true
      problem.value = ''
      return
    }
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
  const own = session.activitySignal()
  const myTicket = ++olderTicket
  const overviewTicket = readTicket
  const active = () => !own.aborted && myTicket === olderTicket && overviewTicket === readTicket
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
    if (session.failActivity(error, own)) return
    olderProblem.value = explain(error)
  } finally {
    if (myTicket === olderTicket) loadingOlder.value = false
  }
}

async function setFuturePaused(action: 'pause' | 'resume') {
  const policy = overview.value?.policy
  if (!policy || controlBusy.value) return
  const own = session.activitySignal()
  if (!controlRetry) {
    controlRetry = { action, revision: policy.revision, key: crypto.randomUUID() }
  }
  const operation = controlRetry
  controlPending.value = operation.action
  controlBusy.value = true
  controlProblem.value = ''
  controlNotice.value = ''
  try {
    const receipt = await activitiesApi.control(
      { action: operation.action, expected_revision: operation.revision },
      operation.key,
      own,
    )
    if (own.aborted) return
    reqController?.abort()
    readTicket += 1
    olderTicket += 1
    loading.value = false
    loadingOlder.value = false
    controlRetry = null
    controlPending.value = null
    const superseded = (overview.value?.policy?.revision ?? 0) > receipt.policy_revision
    if (overview.value?.policy && receipt.policy_revision >= overview.value.policy.revision) {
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
    controlNotice.value = superseded
      ? '此前的安排请求已核对；当前安排以下方最新记录为准。'
      : receipt.starts_paused
        ? '已暂停以后的自主安排；正在进行的这一轮不会被硬打断，书信与交办不受影响。'
        : '已恢复以后的自主安排；有到期机会时会按作息与额度正常衔接。'
  } catch (error) {
    if (own.aborted) return
    if (session.failActivity(error, own)) return
    if (error instanceof ApiFailure && error.status >= 400 && error.status < 500) {
      controlRetry = null
      controlPending.value = null
    }
    controlProblem.value = explain(error)
  } finally {
    if (!own.aborted) controlBusy.value = false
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
    controlPending,
    stopBusy: stop.busy,
    stopReceipt: stop.receipt,
    stopProblem: stop.problem,
    stopPending: stop.pending,
    returnTargetId,
    returningFromDetail,
    hasMore: computed(() => nextBefore.value !== null),
    load: (preservePages = false) => fetchOverviewAndList(false, preservePages),
    reload: () => fetchOverviewAndList(true),
    loadOlder,
    setFuturePaused,
    stopCurrentAttempt: stop.run,
    markOpened,
    clearReturnFlag,
    reset,
  }
}
