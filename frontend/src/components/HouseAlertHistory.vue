<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ApiFailure, explain } from '../api/client'
import { houseAlerts, type HouseAlert } from '../api/houseAlerts'
import { usePrivateScope } from '../composables/usePrivateScope'
import { usePrivateSession } from '../composables/usePrivateSession'
import { isoTime, stampTime } from '../utils/time'
import '../styles/house-alerts.css'

const props = defineProps<{ conversationId: string }>()
const session = usePrivateSession()
const scope = usePrivateScope(() => props.conversationId)
const events = ref<HouseAlert[]>([])
const cursor = ref<number | null>(null)
const more = ref(false)
const loading = ref(false)
const loaded = ref(false)
const problem = ref('')
const wakeEnabled = ref(false)
const historyTitle = ref<HTMLElement | null>(null)
const moreButton = ref<HTMLButtonElement | null>(null)
let ownRequest: AbortController | null = null

const stateLabels: Record<HouseAlert['state'], string> = {
  normal: '恢复正常',
  attention: '需要留意',
  critical: '紧急提醒',
  unknown: '暂时无法确认',
}

function delivery(event: HouseAlert) {
  if (event.state === 'normal') return '恢复情况已留记录，不再等待唤醒'
  if (event.delivery_state === 'completed') return event.receipt ? '米洛的回执' : '米洛已收下'
  if (event.delivery_state === 'running') return '米洛正在看；尚无完成回执'
  if (event.delivery_state === 'blocked') return '本次未完成，保留记录待核对'
  if (event.delivery_state === 'expired') return '原观察已过期，保留历史记录'
  return wakeEnabled.value ? '已保存，依作息与额度等待查看' : '已保存，尚未开启唤醒'
}

async function read(earlier = false) {
  if (loading.value || (earlier && !more.value)) return
  const returnFocus = earlier && document.activeElement === moreButton.value
  const active = scope.capture()
  const controller = new AbortController()
  ownRequest = controller
  loading.value = true
  problem.value = ''
  try {
    const page = await houseAlerts.events(
      props.conversationId,
      earlier ? cursor.value : null,
      AbortSignal.any([session.signal(), controller.signal]),
    )
    if (!active()) return
    const combined = earlier ? [...events.value, ...page.events] : page.events
    events.value = [...new Map(combined.map((event) => [event.id, event])).values()]
    cursor.value = page.next_before
    more.value = page.has_more
    wakeEnabled.value = page.wake_enabled
    loaded.value = true
    if (returnFocus && !more.value) {
      await nextTick()
      if (active() && document.activeElement === document.body) historyTitle.value?.focus()
    }
  } catch (error) {
    if (!active() || controller.signal.aborted) return
    if (error instanceof ApiFailure && error.status === 401) session.fail(error)
    problem.value = explain(error)
  } finally {
    if (active()) loading.value = false
  }
}

watch(
  [() => props.conversationId, () => session.user.value?.id],
  () => {
    ownRequest?.abort()
    events.value = []
    cursor.value = null
    more.value = false
    loaded.value = false
    loading.value = false
    problem.value = ''
    if (session.user.value) void read()
  },
  { immediate: true, flush: 'sync' },
)
onBeforeUnmount(() => ownRequest?.abort())
</script>

<template>
  <section
    class="house-alerts"
    aria-labelledby="house-alert-title"
    :aria-busy="loading"
  >
    <div class="house-alerts-heading">
      <h2
        id="house-alert-title"
        ref="historyTitle"
        tabindex="-1"
      >
        家里的提醒
      </h2>
      <button
        type="button"
        class="text-button"
        :aria-disabled="loading"
        @click="read()"
      >
        {{ loading ? '正在读取…' : '重新读取' }}
      </button>
    </div>
    <p class="small-note">值守只在状态变化时留信；下方是当时的观察与米洛的实际回执。</p>
    <p
      v-if="problem"
      class="feedback error"
      role="alert"
    >
      {{ problem }}
    </p>
    <p
      v-if="!events.length"
      class="small-note"
      role="status"
    >
      {{ loading ? '正在找回值守记录…' : loaded ? '这里还没有状态提醒。' : '记录暂时无法确认。' }}
    </p>
    <ol
      v-else
      class="house-alert-list"
    >
      <li
        v-for="event in events"
        :key="event.id"
        class="house-alert-entry"
      >
        <div class="house-alert-meta">
          <strong>{{ event.sender }}</strong>
          <span
            class="house-alert-state"
            :data-state="event.state"
            >{{ stateLabels[event.state] }}</span
          >
          <time :datetime="isoTime(event.observed_at)">{{ stampTime(event.observed_at) }}</time>
        </div>
        <p class="house-alert-target">{{ event.target_id }}</p>
        <p class="message-body">{{ event.summary }}</p>
        <p class="house-alert-delivery">{{ delivery(event) }}</p>
        <p
          v-if="event.receipt"
          class="message-body house-alert-receipt"
        >
          {{ event.receipt }}
        </p>
      </li>
    </ol>
    <button
      v-if="more"
      ref="moreButton"
      type="button"
      class="text-button"
      :aria-disabled="loading"
      @click="read(true)"
    >
      读取更早的提醒
    </button>
  </section>
</template>
