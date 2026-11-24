import { ref, watch } from 'vue'
import { api, ApiFailure, explain } from '../api/client'
import type { ConversationMessage, ConversationPage, MessageDecision, Revisit } from '../api/client'
import { usePrivateSession } from './usePrivateSession'
import { usePrivateScope } from './usePrivateScope'

const PAGE = 100

function sameStringArray(
  a: readonly string[] | null | undefined,
  b: readonly string[] | null | undefined,
) {
  if (a === b) return true
  if (!a || !b || a.length !== b.length) return false
  return a.every((value, index) => value === b[index])
}

function sameRevisit(a: Revisit | null | undefined, b: Revisit | null | undefined) {
  if (a === b) return true
  if (!a || !b) return false
  return (
    a.id === b.id &&
    a.revision === b.revision &&
    a.state === b.state &&
    a.due_at === b.due_at &&
    a.updated_at === b.updated_at &&
    a.blocked_reason === b.blocked_reason
  )
}

function sameDecision(
  a: MessageDecision | null | undefined,
  b: MessageDecision | null | undefined,
) {
  if (a === b) return true
  if (!a || !b) return false
  return (
    a.state === b.state &&
    a.revision === b.revision &&
    a.decided_at === b.decided_at &&
    a.reply_id === b.reply_id &&
    sameRevisit(a.revisit, b.revisit)
  )
}

function messageChanged(previous: ConversationMessage, incoming: ConversationMessage) {
  return (
    previous.in_reply_to !== incoming.in_reply_to ||
    !sameStringArray(previous.reply_to_ids, incoming.reply_to_ids) ||
    !sameDecision(previous.reply_decision, incoming.reply_decision)
  )
}

// 读过的会话留在内存里，再打开时先原样摆出来，只补读后面新增的；退出或失效时随私密状态清空。
interface Kept {
  messages: ConversationMessage[]
  after: number
  before: number | null
  hasEarlier: boolean
  behind: boolean
}
const kept = new Map<string, Kept>()
usePrivateSession().onClear(() => kept.clear())

// 一个会话（一封信或聊天）的消息、游标与发送。书信和聊天共用。
// 打开时先读最新一页，更早的按需往前读，新来的按 after 往后补；排序只认 sequence，空隙不重编号。
// 往后补的游标只认最新页和补读页确认到的最高序号，往前读的页不能把它拉回去。
export function useConversation(conversationId: () => string | null) {
  const session = usePrivateSession()
  const scope = usePrivateScope(conversationId)
  const messages = ref<ConversationMessage[]>([])
  const loading = ref(false)
  // 已读到最新一页；没读到之前不说哪张没回。
  const settled = ref(false)
  const hasEarlier = ref(false)
  // 上一轮补读读满了一页，后面可能还有，等下一轮。
  const behind = ref(false)
  const problem = ref('')
  let after = 0
  let before: number | null = null
  let decisionsNeedRefresh = false

  function reset() {
    scope.invalidate()
    loading.value = false
    problem.value = ''
    const id = conversationId()
    const entry = id ? kept.get(id) : undefined
    messages.value = entry?.messages ?? []
    settled.value = !!entry
    hasEarlier.value = entry?.hasEarlier ?? false
    behind.value = entry?.behind ?? false
    after = entry?.after ?? 0
    before = entry?.before ?? null
    decisionsNeedRefresh = false
  }

  // 还没读到最新页时不留底，免得下次打开把半截记录当成读全了。
  function keep(id: string) {
    if (!settled.value) return
    kept.set(id, {
      messages: messages.value,
      after,
      before,
      hasEarlier: hasEarlier.value,
      behind: behind.value,
    })
  }

  // 各个方向读到的页都按 sequence 排成阅读顺序；刚发出的信先按服务器返回并入。
  // 已在内存里的消息若服务端返回了更新后的决定或关联，按 ID 就地刷新，不留过期状态。
  function merge(incoming: ConversationMessage[]) {
    if (!incoming.length) return
    const byId = new Map<string, number>()
    messages.value.forEach((message, index) => byId.set(message.id, index))
    let changed = false
    let added = false
    const next = [...messages.value]
    for (const message of incoming) {
      const index = byId.get(message.id)
      if (index === undefined) {
        byId.set(message.id, next.length)
        next.push(message)
        changed = true
        added = true
      } else if (messageChanged(next[index]!, message)) {
        next[index] = message
        changed = true
      }
    }
    if (!changed) return
    if (added) next.sort((a, b) => a.sequence - b.sequence)
    messages.value = next
  }

  async function fetchPage(
    read: (own: AbortSignal) => Promise<ConversationPage>,
    active: () => boolean,
  ) {
    const own = session.signal()
    try {
      const page = await read(own)
      return active() ? page : null
    } catch (error) {
      if (!active()) return null
      throw error
    }
  }

  async function readLatest(id: string, active: () => boolean) {
    const page = await fetchPage((own) => api.latestMessages(id, own), active)
    if (!page) return
    const shouldInitBefore = !settled.value || before === null
    merge(page.messages)
    after = Math.max(after, page.next_after)
    if (shouldInitBefore) {
      before = page.next_before
      hasEarlier.value = page.has_more_before
    }
    behind.value = false
    settled.value = true
    keep(id)
    return page
  }

  // 最新页以外，已展开但尚未收尾的旧消息也可能刚被收下或改约回访。
  // 仅核对这些已读范围，不改分页游标，不为未展开的历史补读。
  async function syncDecisions(id: string, active: () => boolean) {
    const latest = await readLatest(id, active)
    if (!latest) return
    const oldest = latest.next_before
    if (oldest !== null) {
      const pending = messages.value.filter(
        (message) =>
          message.sequence < oldest &&
          (message.reply_decision?.state === 'unprocessed' ||
            message.reply_decision?.state === 'deferred'),
      )
      let through = -1
      for (const message of pending) {
        if (message.sequence <= through) continue
        if (document.hidden || !active()) return
        const page = await fetchPage(
          (own) => api.conversationMessages(id, message.sequence - 1, own),
          active,
        )
        if (!page) return
        merge(page.messages)
        through = page.next_after
        keep(id)
      }
    }
    decisionsNeedRefresh = false
    problem.value = ''
  }

  async function readAfter(id: string, active: () => boolean) {
    const page = await fetchPage((own) => api.conversationMessages(id, after, own), active)
    if (!page) return { count: 0, hasMilo: false }
    const hasMilo = page.messages.some((message) => message.role === 'milo')
    merge(page.messages)
    if (page.messages.length) after = Math.max(after, page.next_after)
    behind.value = page.messages.length === PAGE
    keep(id)
    return { count: page.messages.length, hasMilo }
  }

  // 登录失效交给共享状态清空；其他错误只留在本会话旁边。
  function report(error: unknown) {
    if (session.signal().aborted) return
    if (error instanceof ApiFailure && error.status === 401) session.fail(error)
    else problem.value = explain(error)
  }

  async function run(task: (id: string, active: () => boolean) => Promise<void>) {
    const id = conversationId()
    if (!id) return
    const active = scope.capture()
    if (!active()) return
    loading.value = true
    problem.value = ''
    try {
      await task(id, active)
    } catch (error) {
      if (active()) report(error)
    } finally {
      if (active()) loading.value = false
    }
  }

  // 打开会话：读过的先摆出来再悄悄补读新增并刷新最新一页决定；没读过就读最新一页。
  const load = async () => {
    reset()
    const id = conversationId()
    if (!id || !kept.has(id)) return run(syncDecisions)
    try {
      await catchUp(3, true)
    } catch (error) {
      report(error)
    }
  }

  // 往前读一页更早的。结果只交给发起的那块界面说明，不占用整段的读取状态和提示。
  async function earlier() {
    const id = conversationId()
    if (!id || before === null || !hasEarlier.value) return true
    const active = scope.capture()
    const from = before
    let page
    try {
      page = await fetchPage((own) => api.earlierMessages(id, from, own), active)
    } catch (error) {
      if (error instanceof ApiFailure && error.status === 401) session.fail(error)
      return false
    }
    if (!page) return true
    merge(page.messages)
    before = page.next_before ?? from
    hasEarlier.value = page.has_more_before
    keep(id)
    return true
  }

  // 刷新最新页及已读旧信的未收尾决定；失败留待下次核对，不破坏历史游标。
  async function refreshLatest() {
    const id = conversationId()
    if (!id) return
    const active = scope.capture()
    if (document.hidden || !active()) return
    decisionsNeedRefresh = true
    if (behind.value) return
    try {
      await syncDecisions(id, active)
    } catch (error) {
      if (active()) report(error)
      throw error
    }
  }

  // 增量补读：还没读到最新页时先读最新页；之后每轮最多三页往后补，用于前台刷新。
  // 收到米洛新回信或调用方要求核对决定时，顺手刷新最新一页以同步已有消息的 reply_decision。
  // 出错时抛给调用方决定是否退避。
  async function catchUp(pages = 3, refreshDecisions = false) {
    const id = conversationId()
    if (!id) return
    const active = scope.capture()
    if (refreshDecisions) decisionsNeedRefresh = true
    if (!settled.value) {
      if (!document.hidden) await syncDecisions(id, active)
      return
    }
    for (let page = 0; page < pages && !document.hidden && active(); page += 1) {
      const result = await readAfter(id, active)
      if (result.hasMilo) decisionsNeedRefresh = true
      if (result.count < PAGE) break
    }
    if (decisionsNeedRefresh && !behind.value && !document.hidden && active()) {
      await syncDecisions(id, active)
    }
  }

  // 只负责保存一条来信；草稿、重试键和提示由各自的界面管理。
  async function post(body: string, key: string) {
    const id = conversationId()
    if (!id) return null
    const own = session.signal()
    const active = scope.capture()
    if (!active()) return null
    let message
    try {
      message = await api.postToConversation(id, body, key, own)
    } catch (error) {
      if (!active()) return null
      throw error
    }
    if (!active()) return null
    merge([message])
    keep(id)
    return message
  }

  watch(conversationId, reset, { flush: 'sync' })
  // 登录失效或退出后，本会话内容随之清空。
  watch(
    () => session.user.value?.id,
    () => reset(),
    { flush: 'sync' },
  )

  return {
    messages,
    loading,
    settled,
    hasEarlier,
    behind,
    problem,
    load,
    earlier,
    catchUp,
    refreshLatest,
    post,
    report,
  }
}
