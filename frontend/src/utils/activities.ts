import type {
  AutonomousActivity,
  AutonomousOpportunity,
  AutonomousOverview,
  AutonomousPolicy,
  AutonomousService,
  AutonomousStopReceipt,
} from '../api/activities'
import { describeAttemptStatus } from './activityAttempt'
import { isObservationFresh } from './observation'
import { clockTime, stampTime } from './time'

export { isObservationFresh, observationRemainingMs } from './observation'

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
      label: '状态还看不清',
      tone: 'unknown',
      note: '暂时没读到自主活动的近况记录。',
      expired: false,
    }
  }
  if (!isObservationFresh(service, nowSeconds)) {
    return {
      label: '记录已过有效期',
      tone: 'unknown',
      note: `上次核对（${clockTime(service.observed_at)}）已过有效期，现在开没开还不确定。`,
      expired: true,
    }
  }
  if (service.state === 'scheduled') {
    return {
      label: '已经打开',
      tone: 'calm',
      note: '只在到点或有空闲时叫醒米洛，没到点时不会去打扰。',
      expired: false,
    }
  }
  if (service.state === 'disabled') {
    return {
      label: '还没打开',
      tone: 'calm',
      note:
        service.reason === 'not_registered'
          ? '自主活动目前还没打开，打开以后才会按时叫醒米洛。'
          : '自主活动目前是关着的，不会自动叫醒米洛。',
      expired: false,
    }
  }
  if (service.state === 'cooldown') {
    return {
      label: '等待连接恢复',
      tone: 'warn',
      note: service.retry_at
        ? `连接暂时不稳定，最早 ${clockTime(service.retry_at)} 后再尝试真实安排。`
        : '连接暂时不稳定，正在等待恢复。',
      expired: false,
    }
  }
  if (service.state === 'faulted') {
    return {
      label: '出了故障',
      tone: 'warn',
      note:
        service.reason === 'last_start_failed'
          ? '最近一次没能正常启动，已先停住新安排；这不是米洛自己选了休息。'
          : '自主活动出了故障，已先停住新安排；这不是米洛自己选了休息。',
      expired: false,
    }
  }
  return {
    label: '状态还看不清',
    tone: 'unknown',
    note: '暂时没能确认自主活动现在开没开。',
    expired: false,
  }
}

export function describeOpportunity(opp: AutonomousOpportunity | null | undefined): string {
  if (!opp) return ''
  const when = stampTime(opp.due_at)
  if (opp.source === 'free_choice') {
    return `下一次空闲在 ${when}（到时如果没有来信或交办，米洛可以自己挑一件事，也可以歇着）。`
  }
  return `约好了下一次回来看看的时间：${when}。`
}

export function describePublicationPolicy(policy: AutonomousPolicy | null | undefined): string {
  if (!policy) return '自主活动还没配好。'
  if (policy.publication.mode === 'draft_only') {
    return '只留私密草稿，不会自动对外公开。'
  }
  const kindLabels = policy.publication.kinds
    .map((k) => (k === 'note' ? '近况' : '作品'))
    .join('、')
  return `可以自己发表${kindLabels}（只限活动成果），随时可撤下。`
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
  stop?: AutonomousStopReceipt | null,
): OverviewHeadline {
  const overviewFresh = isObservationFresh(overview, nowSeconds)
  const serviceDisplay = describeServiceStatus(overview.service, nowSeconds)

  if (!overviewFresh) {
    return {
      title: '上次看的记录已过有效期',
      body: '现在还不能确定米洛是不是正在做事，下方保留之前的记录，点“再看一眼”重新核对。',
      tone: 'unknown',
      aside: '旧记录不会假装成此刻还在进行。',
      overviewExpired: true,
    }
  }

  if (overview.current_attempt) {
    const attemptInfo = describeAttemptStatus(overview.current_attempt, nowSeconds, stop)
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

  if (overview.service?.state === 'cooldown' && !serviceDisplay.expired) {
    return {
      title: '连接暂时不稳定，正在等待恢复',
      body: serviceDisplay.note,
      tone: 'calm',
      aside: '已有记录保留，到点后只用真实安排核对连接。',
      overviewExpired: false,
    }
  }
  if (serviceDisplay.tone === 'warn') {
    return {
      title: '自主活动出了故障，暂时不会叫醒米洛',
      body: serviceDisplay.note,
      tone: 'warn',
      aside: '这是出了故障，不是米洛自己选了休息。',
      overviewExpired: false,
    }
  }

  if (!overview.policy) {
    return {
      title: '自主活动还没打开',
      body: '你的账号已经有查看权限；等这边把自主活动打开以后，米洛手边的事就会出现在这里。',
      tone: 'calm',
      aside: '现在什么都还没开，很安静。',
      overviewExpired: false,
    }
  }

  if (!overview.policy.enabled) {
    return {
      title: '自主活动还没打开',
      body: '范围已经配好了，但现在还是关着的；打开以前不会叫醒米洛。',
      tone: 'calm',
      aside: '没有催着每天产出。',
      overviewExpired: false,
    }
  }

  if (overview.policy.starts_paused || overview.readiness.reason === 'paused') {
    return {
      title: '已暂停以后的自主安排',
      body: '不会再叫醒米洛做新的事；已有的想法和记录都原样保留，也不影响书信、纸条和交办。',
      tone: 'calm',
      aside: '什么时候想恢复再点一下就好。',
      overviewExpired: false,
    }
  }

  if (overview.readiness.state === 'blocked') {
    const reasons: Record<string, string> = {
      schedule: '现在不在米洛的作息时段，等回到工作时间再看。',
      budget: '今天安排的次数已经用完了，等明天再看。',
      occupancy: '米洛眼下正忙着回信或交办，手边的事会排在后面。',
      capacity: '存放空间已经到了提醒上限，新的安排先缓一缓。',
      service_unavailable: '自主活动这会儿还没打开或暂不可用，不会开始新一轮。',
    }
    return {
      title: '这会儿暂未开始新一轮',
      body:
        ((overview.readiness.reason && reasons[overview.readiness.reason]) ||
          '当前暂时没有开始新一轮。') + describeOpportunity(overview.next_opportunity),
      tone: overview.readiness.reason === 'service_unavailable' ? 'warn' : 'calm',
      aside: '既有的安排不会丢。',
      overviewExpired: false,
    }
  }

  if (overview.next_opportunity) {
    const isFree = overview.next_opportunity.source === 'free_choice'
    const when = stampTime(overview.next_opportunity.due_at)
    if (overview.readiness.state === 'ready') {
      return {
        title: isFree ? `下一次空闲已到点：${when}` : `下一次查看已到点：${when}`,
        body: isFree
          ? '现在如果没有来信或交办，米洛可以自己挑一件事，也可以歇着。'
          : '这件事已经到了约好的时间，等轮到它时会安静接上。',
        tone: 'calm',
        aside: '等轮到它时会安静接上，不造假进度。',
        overviewExpired: false,
      }
    }
    return {
      title: isFree ? `下一次空闲：${when}` : `下一次查看：${when}`,
      body: isFree
        ? '到时如果没有来信或交办，米洛可以自己挑一件事，也可以歇着。'
        : '已经记好这个时间，到点再回来看看这件事。',
      tone: 'calm',
      aside: '还没到点，这会儿没有在后台空转。',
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
