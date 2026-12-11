<script setup lang="ts">
import { nextTick, ref } from 'vue'
import type { HouseOperation } from '../api/houseAlerts'
import { useHouseOperations } from '../composables/useHouseOperations'
import { isoTime, stampTime } from '../utils/time'
import '../styles/house-alerts.css'

const props = defineProps<{ conversationId: string }>()
const { records, more, loading, loaded, problem, read, current } = useHouseOperations(
  () => props.conversationId,
)
const title = ref<HTMLElement | null>(null)
const moreButton = ref<HTMLButtonElement | null>(null)
const phaseLabels: Record<HouseOperation['phase'], string> = {
  before: '动手前',
  after: '动手后',
  waiting: '等待决定',
  note: '查看记录',
}
const outcomeLabels: Record<HouseOperation['outcome'], string> = {
  planned: '准备处理，尚未执行',
  succeeded: '已完成并核对',
  failed: '处理未成功',
  unknown: '结果仍待核对',
  waiting: '尚未执行',
  no_action: '无需变更',
}
const actionLabels: Record<HouseOperation['action'], string> = {
  observe: '查看',
  restart: '重启',
  isolate: '隔离',
  cleanup: '清理',
  other: '处理',
}
const targetLabels: Record<HouseOperation['target']['kind'], string> = {
  unit: '服务',
  container: '容器',
  process: '进程',
  path: '路径',
  host: '主机',
}

function fromLocalLog(record: HouseOperation) {
  return 'origin' in record && record.origin === 'local_log'
}

function publishedAt(record: HouseOperation) {
  return 'published_at' in record && typeof record.published_at === 'number'
    ? record.published_at
    : null
}

async function earlier() {
  const restoreFocus = document.activeElement === moreButton.value
  const active = current()
  if (!(await read(true)) || !restoreFocus || more.value) return
  await nextTick()
  if (active() && document.activeElement === document.body) title.value?.focus()
}
</script>

<template>
  <section
    class="house-alerts house-operations"
    aria-labelledby="house-operation-title"
    :aria-busy="loading"
  >
    <div class="house-alerts-heading">
      <h2
        id="house-operation-title"
        ref="title"
        tabindex="-1"
      >
        米洛的处理记录
      </h2>
      <button
        type="button"
        class="text-button"
        :aria-disabled="loading"
        @click="read()"
      >
        {{ loading ? '正在读取…' : '重新读取处理记录' }}
      </button>
    </div>
    <p class="small-note">动手前的判断、动手后的核对分别留在这里；准备处理不代表已经完成。</p>
    <p
      v-if="problem"
      class="feedback error"
      role="alert"
    >
      {{ problem }}
    </p>
    <p
      v-if="!records.length"
      class="small-note"
      role="status"
    >
      {{
        loading ? '正在找回处理记录…' : loaded ? '还没有米洛的处理记录。' : '处理记录暂时无法确认。'
      }}
    </p>
    <ol
      v-else
      class="house-alert-list"
    >
      <li
        v-for="record in records"
        :key="record.sequence"
        class="house-alert-entry house-operation-entry"
      >
        <div class="house-alert-meta">
          <strong>{{ record.author }}</strong>
          <span>{{ phaseLabels[record.phase] }}</span>
          <span v-if="fromLocalLog(record)">本机日志补录</span>
          <time :datetime="isoTime(record.recorded_at)">{{ stampTime(record.recorded_at) }}</time>
        </div>
        <p
          v-if="fromLocalLog(record) && publishedAt(record) !== null"
          class="house-alert-target"
        >
          补录时间：{{ stampTime(publishedAt(record)!) }}
        </p>
        <p
          class="house-operation-outcome"
          :data-outcome="record.outcome"
        >
          {{ outcomeLabels[record.outcome] }}
        </p>
        <p class="message-body">{{ record.summary }}</p>
        <dl class="house-operation-facts">
          <div>
            <dt>动作与对象</dt>
            <dd>
              {{ actionLabels[record.action] }} · {{ targetLabels[record.target.kind] }}
              {{ record.target.name }}
            </dd>
          </div>
          <div>
            <dt>身份核对</dt>
            <dd>{{ record.target.identity }}</dd>
          </div>
          <div>
            <dt>现场事实</dt>
            <dd>{{ record.evidence }}</dd>
          </div>
          <div>
            <dt>处理依据</dt>
            <dd>{{ record.authorization }}</dd>
          </div>
          <div>
            <dt>回退办法</dt>
            <dd>{{ record.rollback }}</dd>
          </div>
        </dl>
        <details class="house-operation-reference">
          <summary>关联标识</summary>
          <p class="small-note">同一动作的前后记录沿这个标识对应：{{ record.action_id }}</p>
          <p class="small-note">本次运行：{{ record.run_id }}</p>
          <p class="small-note">原始提醒：{{ record.event_id }}</p>
        </details>
      </li>
    </ol>
    <button
      v-if="more"
      ref="moreButton"
      type="button"
      class="text-button"
      :aria-disabled="loading"
      @click="earlier"
    >
      读取更早的处理记录
    </button>
  </section>
</template>
