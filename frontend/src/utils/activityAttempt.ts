import type {
  AutonomousAttempt,
  AutonomousPublication,
  AutonomousReceipt,
  AutonomousStopReceipt,
} from '../api/activities'
import { handCopy } from '../theme/handCopy'
import { isObservationFresh } from './observation'
import { stampTime } from './time'

const FAILURE_REASON_COPY: Record<NonNullable<AutonomousAttempt['failure_reason']>, string> = {
  execution_failed: '这次做到一半出错了。',
  invalid_result: '这次留下的结果格式没对上，没有自动生效。',
  host_cpu_limit: '机器当时比较忙，按保护规则先停下了这一轮。',
  output_limit: '这一轮写得太长超出了上限，已按保护规则停下。',
  configuration_error: '运行配置有异常，需要本机核对。',
  interrupted: '这一轮中途被打断了。',
}

export interface AttemptStatusDisplay {
  label: string
  tone: 'calm' | 'active' | 'warn' | 'unknown'
  detail: string
  canStop: boolean
  evidenceExpired: boolean
}

export function describeAttemptStatus(
  attempt: AutonomousAttempt,
  nowSeconds: number,
  stop?: AutonomousStopReceipt | null,
): AttemptStatusDisplay {
  const fresh = isObservationFresh(attempt, nowSeconds)
  const inFlight =
    attempt.state === 'reserved' || attempt.state === 'running' || attempt.state === 'stopping'

  if (inFlight && stop?.attempt_id === attempt.id && stop.state === 'confirmed') {
    return {
      label: '已经停稳了，最终记录还在核对',
      tone: 'unknown',
      detail: '已经确认停稳；最终是正常结束、叫停还是到点收尾，以重读的记录为准。',
      canStop: false,
      evidenceExpired: !fresh,
    }
  }

  if (inFlight && !fresh) {
    return {
      label: '状态待重核',
      tone: 'unknown',
      detail: '上次看的记录已过有效期，现在还不确定是不是还在做，点“再看一眼”重新核对。',
      canStop: false,
      evidenceExpired: true,
    }
  }

  if (inFlight && stop?.attempt_id === attempt.id && stop.state === 'requested') {
    return {
      label: '正在停下这一次',
      tone: 'active',
      detail: '已递出停止请求，还在等确认停稳，可以再核对一下。',
      canStop: false,
      evidenceExpired: false,
    }
  }

  switch (attempt.state) {
    case 'reserved':
      return {
        label: '刚接上这一轮',
        tone: 'active',
        detail: attempt.deadline_at
          ? `已经留好这一轮的时间，最晚到 ${stampTime(attempt.deadline_at)}。`
          : '已经留好这一轮的时间，准备开始。',
        canStop: true,
        evidenceExpired: false,
      }
    case 'running':
      return {
        label: '这一轮正在做',
        tone: 'active',
        detail: attempt.started_at
          ? `从 ${stampTime(attempt.started_at)} 开始，这一轮算一次。`
          : '这一轮正在进行中。',
        canStop: true,
        evidenceExpired: false,
      }
    case 'stopping':
      return {
        label: '正在停下这一次',
        tone: 'active',
        detail: '已收到停止请求，正在等确认停稳；没确认前不当作已结束。',
        canStop: false,
        evidenceExpired: false,
      }
    case 'completed':
      return {
        label: '这一轮结束了',
        tone: 'calm',
        detail: attempt.ended_at
          ? `于 ${stampTime(attempt.ended_at)} 正常结束；目标是否做完看下方回执。`
          : '这一轮已正常结束。',
        canStop: false,
        evidenceExpired: false,
      }
    case 'cancelled':
      return {
        label: '已确认停下',
        tone: 'calm',
        detail: attempt.ended_at
          ? `已于 ${stampTime(attempt.ended_at)} 确认停下，之前已经发生的改动会保留。`
          : '已确认停下，之前已经发生的改动会保留。',
        canStop: false,
        evidenceExpired: false,
      }
    case 'timed_out':
      return {
        label: '到点收尾了',
        tone: 'warn',
        detail: attempt.ended_at
          ? `于 ${stampTime(attempt.ended_at)} 达到单轮时限并收尾。`
          : '这一轮达到了单轮时限并收尾。',
        canStop: false,
        evidenceExpired: false,
      }
    case 'failed':
      return {
        label: '这次没跑通',
        tone: 'warn',
        detail: attempt.failure_reason
          ? FAILURE_REASON_COPY[attempt.failure_reason]
          : '这次尝试未能顺利完成。',
        canStop: false,
        evidenceExpired: false,
      }
    case 'needs_reconciliation':
      return {
        label: '情况尚待核对',
        tone: 'warn',
        detail:
          '上次执行或停止回执未完整确认，现有占用已按保护规则保留，不会自动重跑；需本机核对后放行。',
        canStop: false,
        evidenceExpired: false,
      }
  }
}

export function describeReceiptChoice(receipt: AutonomousReceipt): {
  badge: string
  aside: string
  asideHand: boolean
  goalLine: string
  nextLine: string
} {
  const goalLine =
    receipt.goal_completed === true
      ? '这件事的目标已经告一段落。'
      : receipt.goal_completed === false
        ? '这一轮结束了，但整件事还没全部做完。'
        : ''
  const nextLine =
    typeof receipt.next_check_at === 'number'
      ? `米洛约了 ${stampTime(receipt.next_check_at)} 再回来看看。`
      : receipt.choice === 'rest'
        ? '这次没有设下一次时间，先歇一歇。'
        : ''

  switch (receipt.choice) {
    case 'rest':
      return {
        badge: '决定先歇一歇',
        aside: handCopy.activityRestAside,
        asideHand: true,
        goalLine,
        nextLine,
      }
    case 'defer':
      return {
        badge: '留到下次再看',
        aside: '记好时间，到时候再接着来。',
        asideHand: false,
        goalLine,
        nextLine,
      }
    case 'continue':
      return { badge: '打算接着做', aside: '', asideHand: false, goalLine, nextLine }
    case 'finish':
      return { badge: '这一段完成了', aside: '', asideHand: false, goalLine, nextLine }
    case 'set_aside':
      return {
        badge: '先搁在一边',
        aside: '不想继续就先放下，不算失败。',
        asideHand: false,
        goalLine,
        nextLine,
      }
    default:
      return { badge: '已留下回执', aside: '', asideHand: false, goalLine, nextLine }
  }
}

export function describePublication(pub: AutonomousPublication): {
  kindLabel: string
  stateLabel: string
  isPublishedStamp: boolean
  isWarn: boolean
  note: string
  publicRoute: string | null
} {
  const kindLabel = pub.kind === 'note' ? '公开近况' : '公开作品'
  const revText = pub.revision !== null ? `第 ${pub.revision} 版` : ''
  const fileNote = pub.file_ids.length ? `，关联 ${pub.file_ids.length} 份文件` : ''

  switch (pub.state) {
    case 'published':
      return {
        kindLabel,
        stateLabel: '已公开',
        isPublishedStamp: true,
        isWarn: false,
        note: `已发表为${kindLabel}${revText ? `（${revText}）` : ''}${fileNote}。`,
        publicRoute:
          pub.content_id !== null
            ? pub.kind === 'note'
              ? `/notes/${pub.content_id}`
              : `/works/${pub.content_id}`
            : null,
      }
    case 'draft':
      return {
        kindLabel,
        stateLabel: '私密草稿',
        isPublishedStamp: false,
        isWarn: false,
        note: `已存为${kindLabel}草稿${revText ? `（${revText}）` : ''}${fileNote}，目前未对外公开。`,
        publicRoute: null,
      }
    case 'withdrawn':
      return {
        kindLabel,
        stateLabel: '已从公开页撤下',
        isPublishedStamp: false,
        isWarn: false,
        note: `该${kindLabel}${revText ? `（${revText}）` : ''}已撤下；本次活动的私密回执与封存文件仍原样保留。`,
        publicRoute: null,
      }
    case 'failed':
      return {
        kindLabel,
        stateLabel: '发表未完成',
        isPublishedStamp: false,
        isWarn: true,
        note: `这次${kindLabel}发表没有完成，私密成果已原样留存。`,
        publicRoute: null,
      }
    case 'needs_reconciliation':
      return {
        kindLabel,
        stateLabel: '发表结果待核对',
        isPublishedStamp: false,
        isWarn: true,
        note: `尚不能确认这次${kindLabel}是否已发布成功，需核对后再决定，不会自动重发。`,
        publicRoute: null,
      }
  }
}

/**
 * 同一轮尝试里若同时包含 draft + publish（或再加 withdraw），
 * 后端会按动作返回多条指向同一 (kind, content_id, revision, state) 的记录。
 * 折叠完全相同的已落盘修订，避免页面并排出现重复的“已公开/已撤下”条目；
 * 不同修订（如第 1 版已公开 + 第 2 版新草稿）及 failed / needs_reconciliation 始终完整保留。
 */
export function collapseRedundantPublications(
  publications: AutonomousPublication[] | null,
): AutonomousPublication[] {
  if (!publications || !publications.length) return []
  const seen = new Map<string, number>()
  const result: AutonomousPublication[] = []
  for (const pub of publications) {
    const isResolved =
      (pub.state === 'published' || pub.state === 'draft' || pub.state === 'withdrawn') &&
      pub.content_id !== null &&
      pub.revision !== null
    if (!isResolved) {
      result.push(pub)
      continue
    }
    const key = `${pub.kind}:${pub.content_id}:${pub.revision}:${pub.state}:${pub.file_ids.join(',')}`
    const existingIndex = seen.get(key)
    const prev = existingIndex === undefined ? undefined : result[existingIndex]
    if (existingIndex === undefined || prev === undefined) {
      seen.set(key, result.length)
      result.push(pub)
    } else if (
      pub.updated_at !== null &&
      (prev.updated_at === null || pub.updated_at > prev.updated_at)
    ) {
      result[existingIndex] = pub
    }
  }
  return result
}
