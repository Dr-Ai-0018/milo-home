import type {
  AutonomousActivity,
  AutonomousOpportunity,
  AutonomousOverview,
  AutonomousPolicy,
  AutonomousService,
} from '../api/activities'
import { describeAttemptStatus } from './activityAttempt'
import { clockTime, stampTime } from './time'

export interface TimedObservation {
  observed_at: number
  expires_at: number
}

// 单条观察的独立有效期判断：时钟回退、无区间或已到期一律视为过期，不凭旧证据假装新鲜。
export function observationRemainingMs(
  obs: TimedObservation | null | undefined,
  nowSeconds: number,
): number {
  if (
    !obs ||
    typeof obs.observed_at !== 'number' ||
    typeof obs.expires_at !== 'number' ||
    obs.expires_at <= obs.observed_at ||
    nowSeconds < obs.observed_at ||
    nowSeconds >= obs.expires_at
  ) {
    return 0
  }
  return Math.max(0, obs.expires_at - nowSeconds) * 1000
}

export function isObservationFresh(
  obs: TimedObservation | null | undefined,
  nowSeconds: number,
): boolean {
  return observationRemainingMs(obs, nowSeconds) > 0
}

export function observedClockLabel(observedAt: number): string {
  return `${clockTime(observedAt)} 看的记录`
}

const ACTIVITY_STATE_LABEL: Record<AutonomousActivity['state'], string> = {
  planned: '打算做',
  set_aside: '先搁下了',
  completed: '已经做完',
  closed: '已收尾',
}

export function activityStateLabel(state: AutonomousActivity['state']): string {
  return ACTIVITY_STATE_LABEL[state]
}

export interface ServiceStatusDisplay {
  label: string
  tone: 'calm' | 'warn' | 'unknown'
  note: string
  expired: boolean
}

export function describeServiceStatus(
  service: AutonomousService | null | undefined,
  nowSeconds: number,
): ServiceStatusDisplay {
  if (!service) {
    return {
      label: '服务情况未知',
      tone: 'unknown',
      note: '暂未读到独立活动服务的观察证据。',
      expired: false,
    }
  }
  if (!isObservationFresh(service, nowSeconds)) {
    return {
      label: '服务观察已过期',
      tone: 'unknown',
      note: `上次服务观察（${clockTime(service.observed_at)}）已过期，当前服务状态按未知处理。`,
      expired: true,
    }
  }
  if (service.state === 'scheduled') {
    return {
      label: '活动服务已排班',
      tone: 'calm',
      note: '只在有到期安排或自由机会时才会唤醒，空闲时零调用。',
      expired: false,
    }
  }
  if (service.state === 'disabled') {
    return {
      label: '活动服务未启用',
      tone: 'calm',
      note:
        service.reason === 'not_registered'
          ? '目前尚未登记活动定时服务。'
          : '自主活动服务当前处于关闭状态。',
      expired: false,
    }
  }
  if (service.state === 'faulted') {
    return {
      label: '活动服务出现故障',
      tone: 'warn',
      note:
        service.reason === 'last_start_failed'
          ? '最近一次活动服务启动失败，已锁住新领取，这不是米洛选择休息。'
          : '自主活动服务报告故障，已暂停自动领取；这不是米洛选择休息。',
      expired: false,
    }
  }
  return {
    label: '服务情况未知',
    tone: 'unknown',
    note: '目前未能确认活动服务的运行状态。',
    expired: false,
  }
}

export function describeOpportunity(opp: AutonomousOpportunity | null | undefined): string {
  if (!opp) return ''
  const when = stampTime(opp.due_at)
  if (opp.source === 'free_choice') {
    return `下一次自由选择机会在 ${when}（届时若没有来信或交办，米洛可以自己挑一件事，也可以歇着）。`
  }
  return `已留好下一次查看时间：${when}。`
}

export function describePublicationPolicy(policy: AutonomousPolicy | null | undefined): string {
  if (!policy) return '尚未登记自主活动政策。'
  if (policy.publication.mode === 'draft_only') {
    return '发表权限：默认私密草稿（不会自动对外公开）。'
  }
  const kindLabels = policy.publication.kinds
    .map((k) => (k === 'note' ? '近况' : '作品'))
    .join('、')
  return `发表权限：已授权可自行发表${kindLabels}（仅限活动成果白名单，随时可撤下）。`
}

export interface OverviewHeadline {
  title: string
  body: string
  tone: 'calm' | 'active' | 'warn' | 'unknown'
  aside: string
  overviewExpired: boolean
}

export function describeOverviewHeadline(
  overview: AutonomousOverview,
  nowSeconds: number,
): OverviewHeadline {
  const overviewFresh = isObservationFresh(overview, nowSeconds)
  const serviceDisplay = describeServiceStatus(overview.service, nowSeconds)

  if (!overviewFresh) {
    return {
      title: '上次观察已过有效期',
      body: '当前不能确认米洛是否正在做事或服务是否排班，下方保留历史记录，点“再看一眼”重新核对。',
      tone: 'unknown',
      aside: '旧记录不会假装成此刻还在进行。',
      overviewExpired: true,
    }
  }

  if (overview.current_attempt) {
    const attemptInfo = describeAttemptStatus(overview.current_attempt, nowSeconds)
    const pauseNote = overview.policy?.starts_paused
      ? '（已暂停以后的安排，但不会硬打断这一次。）'
      : ''
    return {
      title: attemptInfo.label,
      body: `${attemptInfo.detail}${pauseNote}`,
      tone: attemptInfo.tone,
      aside:
        overview.current_attempt.state === 'needs_reconciliation'
          ? '没核清之前不会自动重跑。'
          : '这一轮做完后会留下简明回执。',
      overviewExpired: false,
    }
  }

  if (serviceDisplay.tone === 'warn') {
    return {
      title: '活动服务遇到故障，暂未自动继续',
      body: serviceDisplay.note,
      tone: 'warn',
      aside: '这是服务故障，不是米洛自己选了休息。',
      overviewExpired: false,
    }
  }

  if (!overview.policy) {
    return {
      title: '目前还没有登记自主活动安排',
      body: '你的账号已有查看资格；等本机登记并启用活动政策后，米洛手边的事会出现在这里。',
      tone: 'calm',
      aside: '现在什么都还没开，很安静。',
      overviewExpired: false,
    }
  }

  if (!overview.policy.enabled) {
    return {
      title: '自主活动目前未启用',
      body: '已有活动政策记录，但现在处于关闭状态；开启前不会安排或唤醒活动轮次。',
      tone: 'calm',
      aside: '没有催着每天产出。',
      overviewExpired: false,
    }
  }

  if (overview.policy.starts_paused || overview.readiness.reason === 'paused') {
    return {
      title: '已暂停以后的自主安排',
      body: '不会再开启新的自主活动轮次；已有的想法和记录都原样保留，也不影响书信、纸条和交办。',
      tone: 'calm',
      aside: '什么时候想恢复再点一下就好。',
      overviewExpired: false,
    }
  }

  if (overview.next_opportunity) {
    const isFree = overview.next_opportunity.source === 'free_choice'
    if (overview.readiness.state === 'ready') {
      return {
        title: isFree ? '有一次已到点的自由选择机会' : '有一件打算做的事已到查看时间',
        body: describeOpportunity(overview.next_opportunity),
        tone: 'calm',
        aside: '等轮到它时会安静接上，不造假进度。',
        overviewExpired: false,
      }
    }
    return {
      title: isFree ? '留了一次自由选择机会' : '留好了下一次查看时间',
      body: describeOpportunity(overview.next_opportunity),
      tone: 'calm',
      aside: '还没到点，这会儿没有在后台空转。',
      overviewExpired: false,
    }
  }

  if (overview.readiness.state === 'blocked') {
    const reasonMap: Record<string, string> = {
      schedule: '当前不在允许工作的作息时段，等回到作息窗口后再看。',
      budget: '今日共同额度已用完，等次日再看。',
      occupancy: '米洛眼下正忙着别的对话或交办，手边的事会排在后面。',
      capacity: '当前存储容量已到提醒上限，新活动轮次先暂缓。',
      service_unavailable: '自主活动服务当前不可用，暂未领取新轮次。',
    }
    const reasonText =
      (overview.readiness.reason && reasonMap[overview.readiness.reason]) ||
      '当前暂时没有开始新轮次。'
    return {
      title: '这会儿暂未开始新轮次',
      body: reasonText,
      tone: overview.readiness.reason === 'service_unavailable' ? 'warn' : 'calm',
      aside: '既有的安排不会丢。',
      overviewExpired: false,
    }
  }

  return {
    title: '这会儿没有排着的新安排',
    body: '米洛当前没有待到点的自主安排；休息、没设下一次时间都是正常状态。',
    tone: 'calm',
    aside: '不急着每天非要交点什么。',
    overviewExpired: false,
  }
}
