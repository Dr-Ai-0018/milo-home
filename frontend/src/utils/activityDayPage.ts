import type { Schedule } from '../api/client'
import type {
  AutonomousActivity,
  AutonomousAttempt,
  AutonomousOpportunity,
  AutonomousOverview,
  AutonomousStopReceipt,
} from '../api/activities'
import { describeOverviewHeadline, describeServiceStatus } from './activities'
import { describeAttemptStatus } from './activityAttempt'
import { clockTime, dayHours, dayLabel, sameDay, stampTime, windowHours } from './time'
import { isObservationFresh } from './observation'

const WEEKDAY_FORMATTER = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  weekday: 'short',
})

export function formatDayHeading(seconds: number): string {
  const datePart = dayLabel(seconds, seconds)
  const weekday = WEEKDAY_FORMATTER.format(seconds * 1000)
  return `${datePart} ${weekday}`
}

export interface ScheduleStripWindow {
  key: string
  leftPct: number
  widthPct: number
  phase: 'working' | 'winding_down'
}

// 仅在作息已配置且未暂停、且今天确实有窗口时铺底色；空作息只画空轨道，不把空白说成休息。
export function buildScheduleStrip(schedule: Schedule | null | undefined): ScheduleStripWindow[] {
  if (!schedule || !schedule.configured || schedule.paused) return []
  const windows = schedule.today?.windows
  if (!windows?.length) return []
  return windows
    .map((win) => {
      const start = Math.max(0, Math.min(24, windowHours(win.start)))
      const end = Math.max(start, Math.min(24, windowHours(win.end)))
      return {
        key: `${win.start}-${win.end}-${win.phase}`,
        leftPct: Number(((start / 24) * 100).toFixed(2)),
        widthPct: Number((((end - start) / 24) * 100).toFixed(2)),
        phase: win.phase,
      }
    })
    .filter((win) => win.widthPct > 0)
}

export function nowIndicatorPct(observedAt: number): number {
  const pct = (dayHours(observedAt) / 24) * 100
  return Number(Math.max(0, Math.min(100, pct)).toFixed(2))
}

export interface StripMark {
  leftPct: number
  widthPct: number
  kind: 'run' | 'blot' | 'done' | 'next'
}

export function attemptStripMark(
  attempt: AutonomousAttempt | null | undefined,
  observedAt: number,
): StripMark | null {
  if (!attempt) return null
  const startTs = attempt.started_at ?? attempt.created_at
  if (!sameDay(startTs, observedAt)) return null
  const startH = dayHours(startTs)
  const endTs = attempt.ended_at ?? observedAt
  const endH = sameDay(endTs, observedAt) ? Math.max(dayHours(endTs), startH + 0.2) : 24
  const leftPct = Number(Math.max(0, Math.min(98.5, (startH / 24) * 100)).toFixed(2))
  const widthPct = Number(
    Math.max(1.2, Math.min(100 - leftPct, ((endH - startH) / 24) * 100)).toFixed(2),
  )
  const kind: StripMark['kind'] =
    attempt.state === 'failed' || attempt.state === 'needs_reconciliation'
      ? 'blot'
      : attempt.state === 'reserved' || attempt.state === 'running' || attempt.state === 'stopping'
        ? 'run'
        : 'done'
  return { leftPct, widthPct, kind }
}

export function nextOpportunityStripMark(
  opp: AutonomousOpportunity | null | undefined,
  observedAt: number,
): StripMark | null {
  if (!opp || !sameDay(opp.due_at, observedAt)) return null
  const leftPct = Number(Math.max(0, Math.min(97.8, (dayHours(opp.due_at) / 24) * 100)).toFixed(2))
  return { leftPct, widthPct: 1.8, kind: 'next' }
}

export function resolveActivityTitle(
  activityId: string | null | undefined,
  activities: readonly AutonomousActivity[],
): string {
  if (!activityId) return ''
  return activities.find((item) => item.id === activityId)?.title ?? ''
}

export function formatOpportunityMarginTime(dueAt: number, observedAt: number): string {
  return sameDay(dueAt, observedAt) ? clockTime(dueAt) : dayLabel(dueAt, observedAt)
}

export function isAttemptInFlight(attempt: AutonomousAttempt | null | undefined): boolean {
  if (!attempt) return false
  return attempt.state === 'reserved' || attempt.state === 'running' || attempt.state === 'stopping'
}

export function isAttemptBlot(attempt: AutonomousAttempt | null | undefined): boolean {
  if (!attempt) return false
  return attempt.state === 'failed' || attempt.state === 'needs_reconciliation'
}

export function shortAttemptLabel(
  attempt: AutonomousAttempt,
  nowSeconds: number,
  stopReceipt: AutonomousStopReceipt | null,
): string {
  const info = describeAttemptStatus(attempt, nowSeconds, stopReceipt)
  if (attempt.state === 'running' && info.tone === 'active') return '正在做'
  if (attempt.state === 'reserved' && info.tone === 'active') return '刚接上'
  if (attempt.state === 'stopping' || stopReceipt?.state === 'requested') return '正在停下'
  if (attempt.state === 'needs_reconciliation') return '还在核对'
  if (attempt.state === 'failed') return '这次没跑通'
  return info.label
}

export interface DayPageState {
  sentence: string
  stale: boolean
  paused: boolean
  notEnabled: boolean
  faulted: boolean
  hasActiveAttempt: boolean
}

export function describeDayPageState(
  overview: AutonomousOverview,
  activities: readonly AutonomousActivity[],
  nowSeconds: number,
  stopReceipt: AutonomousStopReceipt | null,
): DayPageState {
  const overviewFresh = isObservationFresh(overview, nowSeconds)
  const serviceInfo = describeServiceStatus(overview.service, nowSeconds)
  const current = overview.current_attempt
  const hasActiveAttempt = isAttemptInFlight(current)

  if (!overviewFresh) {
    return {
      sentence: `这页停在 ${clockTime(overview.observed_at)}（已过有效期），之后的情况还不知道。`,
      stale: true,
      paused: !!overview.policy?.starts_paused,
      notEnabled: !overview.policy || !overview.policy.enabled,
      faulted: false,
      hasActiveAttempt,
    }
  }

  if (current) {
    const title = resolveActivityTitle(current.activity_id, activities)
    const subject = title ? `「${title}」` : '自选的一轮'
    const startClock = clockTime(current.started_at ?? current.created_at)
    const attemptInfo = describeAttemptStatus(current, nowSeconds, stopReceipt)
    if (stopReceipt?.attempt_id === current.id && stopReceipt.state === 'confirmed') {
      return {
        sentence: `${subject}已经停稳了，最终记录还在核对。`,
        stale: false,
        paused: !!overview.policy?.starts_paused,
        notEnabled: false,
        faulted: serviceInfo.tone === 'warn',
        hasActiveAttempt,
      }
    }
    if (isAttemptBlot(current)) {
      return {
        sentence: `${subject}这次中途停了，记录还在核对。`,
        stale: false,
        paused: !!overview.policy?.starts_paused,
        notEnabled: false,
        faulted: serviceInfo.tone === 'warn',
        hasActiveAttempt: false,
      }
    }
    if (current.state === 'stopping' || stopReceipt?.state === 'requested') {
      return {
        sentence: `现在：正在停下${subject}，尚未确认结束。`,
        stale: false,
        paused: !!overview.policy?.starts_paused,
        notEnabled: false,
        faulted: serviceInfo.tone === 'warn',
        hasActiveAttempt,
      }
    }
    if (attemptInfo.evidenceExpired) {
      return {
        sentence: `这页停在 ${clockTime(current.observed_at)}（已过有效期），现在还不确定是不是还在做。`,
        stale: true,
        paused: !!overview.policy?.starts_paused,
        notEnabled: false,
        faulted: serviceInfo.tone === 'warn',
        hasActiveAttempt,
      }
    }
    const pauseNote = overview.policy?.starts_paused ? '（以后的安排已暂停，不会打断这一轮。）' : ''
    return {
      sentence: `现在：正在做${subject}，${startClock} 开始。${pauseNote}`,
      stale: false,
      paused: !!overview.policy?.starts_paused,
      notEnabled: false,
      faulted: serviceInfo.tone === 'warn',
      hasActiveAttempt,
    }
  }

  if (overview.service?.state === 'cooldown' && !serviceInfo.expired) {
    return {
      sentence: '连接暂时不稳定，正在等待恢复；已有记录都保留着。',
      stale: false,
      paused: !!overview.policy?.starts_paused,
      notEnabled: false,
      faulted: false,
      hasActiveAttempt: false,
    }
  }
  if (serviceInfo.tone === 'warn') {
    return {
      sentence: '自主活动出了故障，暂时不会叫醒米洛。',
      stale: false,
      paused: !!overview.policy?.starts_paused,
      notEnabled: false,
      faulted: true,
      hasActiveAttempt: false,
    }
  }

  if (!overview.policy || !overview.policy.enabled) {
    return {
      sentence: '自主活动还没打开，打开以后这页才会记事。',
      stale: false,
      paused: false,
      notEnabled: true,
      faulted: false,
      hasActiveAttempt: false,
    }
  }

  if (overview.policy.starts_paused || overview.readiness.reason === 'paused') {
    return {
      sentence: '以后的自主安排已暂停，不会再叫醒米洛。',
      stale: false,
      paused: true,
      notEnabled: false,
      faulted: false,
      hasActiveAttempt: false,
    }
  }

  if (overview.next_opportunity) {
    const isFree = overview.next_opportunity.source === 'free_choice'
    const isReady = overview.readiness.state === 'ready'
    const when = sameDay(overview.next_opportunity.due_at, overview.observed_at)
      ? clockTime(overview.next_opportunity.due_at)
      : stampTime(overview.next_opportunity.due_at)
    const sentence = isReady
      ? isFree
        ? `下一次空闲已到点（${when}），如果没有来信或交办，米洛这会儿可以自己挑一件事，也可以歇着。`
        : `下一次查看已到点（${when}），这会儿可以回来看看这件事。`
      : isFree
        ? `下一次空闲在 ${when}，还没到点时不会去叫醒米洛。`
        : `下一次查看在 ${when}，到点再回来看看这件事。`
    return {
      sentence,
      stale: false,
      paused: false,
      notEnabled: false,
      faulted: false,
      hasActiveAttempt: false,
    }
  }

  const fallback = describeOverviewHeadline(overview, nowSeconds, stopReceipt)
  return {
    sentence: fallback.body,
    stale: fallback.overviewExpired,
    paused: false,
    notEnabled: false,
    faulted: fallback.tone === 'warn',
    hasActiveAttempt: false,
  }
}
