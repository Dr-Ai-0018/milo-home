<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import type { Schedule } from '../../api/client'
import type {
  AutonomousActivity,
  AutonomousAttempt,
  AutonomousOverview,
  AutonomousStopReceipt,
} from '../../api/activities'
import { handCopy } from '../../theme/handCopy'
import { describeServiceStatus, observedClockLabel } from '../../utils/activities'
import { describeAttemptStatus } from '../../utils/activityAttempt'
import {
  describeDayPageState,
  formatDayHeading,
  formatOpportunityMarginTime,
  isAttemptBlot,
  resolveActivityTitle,
  shortAttemptLabel,
} from '../../utils/activityDayPage'
import { clockTime, stampTime } from '../../utils/time'
import HandNote from '../ink/HandNote.vue'
import PaperSheet from '../ink/PaperSheet.vue'
import ActivitiesDayStrip from './ActivitiesDayStrip.vue'
import '../../styles/activities-day.css'

const props = defineProps<{
  overview: AutonomousOverview
  activities: AutonomousActivity[]
  schedule: Schedule | null
  nowSeconds: number
  loading: boolean
  stopBusy: boolean
  stopReceipt: AutonomousStopReceipt | null
  stopProblem: string
  stopPending: boolean
}>()

const emit = defineEmits<{
  reload: [event: MouseEvent]
  stopCurrent: [attempt: AutonomousAttempt, event: MouseEvent]
  openActivity: [activityId: string]
}>()

const confirmingStop = ref(false)
const stopAskEl = ref<HTMLButtonElement | null>(null)
const stopCancelEl = ref<HTMLButtonElement | null>(null)
const stopConfirmEl = ref<HTMLElement | null>(null)

const dayHeading = computed(() => formatDayHeading(props.overview.observed_at))
const dayState = computed(() =>
  describeDayPageState(props.overview, props.activities, props.nowSeconds, props.stopReceipt),
)
const serviceInfo = computed(() => describeServiceStatus(props.overview.service, props.nowSeconds))
const currentAttemptInfo = computed(() =>
  props.overview.current_attempt
    ? describeAttemptStatus(props.overview.current_attempt, props.nowSeconds, props.stopReceipt)
    : null,
)
const currentTitle = computed(
  () =>
    resolveActivityTitle(props.overview.current_attempt?.activity_id, props.activities) ||
    '自选的一轮',
)
const currentBlot = computed(() => isAttemptBlot(props.overview.current_attempt))
const currentShortState = computed(() =>
  props.overview.current_attempt
    ? shortAttemptLabel(props.overview.current_attempt, props.nowSeconds, props.stopReceipt)
    : '',
)

const showCurrentRow = computed(
  () =>
    !!props.overview.current_attempt &&
    !!currentAttemptInfo.value &&
    (!dayState.value.stale || currentAttemptInfo.value.canStop || props.stopPending),
)
const showNextRow = computed(
  () =>
    !!props.overview.next_opportunity &&
    !dayState.value.stale &&
    !dayState.value.paused &&
    !dayState.value.notEnabled &&
    !dayState.value.faulted,
)
const nextTitle = computed(() =>
  resolveActivityTitle(props.overview.next_opportunity?.activity_id, props.activities),
)

// 真需要处理的状态（开启配置但定时未开、或记录未知/过期且总览未过期）留在纸内提示。
const heroServiceNotice = computed(() => {
  if (dayState.value.stale || dayState.value.faulted) return null
  if (serviceInfo.value.tone === 'unknown') return serviceInfo.value
  if (props.overview.policy?.enabled && props.overview.service?.state === 'disabled') {
    return serviceInfo.value
  }
  return null
})

watch(
  () => [
    props.overview.current_attempt?.id ?? null,
    currentAttemptInfo.value?.canStop ?? false,
    props.stopPending,
  ],
  async ([attemptId, canStop, pending], [previousAttemptId]) => {
    if (!confirmingStop.value) return
    if (attemptId === previousAttemptId && canStop && !pending) return
    const focusedInside = !!stopConfirmEl.value?.contains(document.activeElement)
    confirmingStop.value = false
    if (!focusedInside) return
    await nextTick()
    if (document.activeElement === document.body) {
      document.getElementById('activities-now-title')?.focus({ preventScroll: true })
    }
  },
)

async function openStopConfirm() {
  if (props.stopBusy) return
  confirmingStop.value = true
  await nextTick()
  stopCancelEl.value?.focus({ preventScroll: true })
}

async function cancelStopConfirm() {
  if (props.stopBusy) return
  confirmingStop.value = false
  await nextTick()
  stopAskEl.value?.focus({ preventScroll: true })
}

function submitStop(attempt: AutonomousAttempt, event: MouseEvent) {
  if (props.stopBusy) return
  emit('stopCurrent', attempt, event)
}
</script>

<template>
  <PaperSheet
    as="article"
    paper="grid"
    tape="left"
    :tilt="-0.4"
    class="day-page"
    :class="{ 'is-stale': dayState.stale }"
    aria-labelledby="day-page-title"
  >
    <header class="day-head">
      <h2
        id="day-page-title"
        class="day-date"
      >
        <span>{{ dayHeading }}</span>
        <HandNote
          size="md"
          class="day-date-hand"
          aria-hidden="true"
          >{{ handCopy.dayPageAside }}</HandNote
        >
      </h2>
      <div class="day-seen">
        <span>{{ observedClockLabel(overview.observed_at) }}</span>
        <span aria-hidden="true">·</span>
        <button
          type="button"
          class="text-button activities-refresh-link"
          :aria-disabled="loading"
          :aria-busy="loading"
          @click="!loading && emit('reload', $event)"
        >
          {{ loading ? '正在核对…' : '再看一眼' }}
        </button>
      </div>
    </header>

    <p
      v-if="!dayState.notEnabled"
      id="activities-now-title"
      class="day-status-line activities-hero-title"
      :class="{ 'is-fault': dayState.faulted }"
      role="status"
      tabindex="-1"
    >
      {{ dayState.sentence }}
    </p>

    <ActivitiesDayStrip
      :schedule="schedule"
      :observed-at="overview.observed_at"
      :current-attempt="overview.current_attempt"
      :next-opportunity="overview.next_opportunity"
      :paused="dayState.paused"
      :stale="dayState.stale"
      :not-enabled="dayState.notEnabled"
      :faulted="dayState.faulted"
    />

    <p
      v-if="dayState.notEnabled"
      id="activities-now-title"
      class="day-clip-note activities-hero-title"
      role="status"
      tabindex="-1"
    >
      {{ dayState.sentence }}
    </p>

    <ol
      v-if="showCurrentRow || showNextRow"
      class="day-rows"
    >
      <li
        v-if="showCurrentRow && overview.current_attempt && currentAttemptInfo"
        class="day-row is-new"
        :class="{ 'is-now': !currentBlot && !dayState.stale }"
      >
        <div class="day-time">
          {{
            clockTime(overview.current_attempt.started_at ?? overview.current_attempt.created_at)
          }}
        </div>
        <div class="day-row-body">
          <div class="day-what">
            <span
              class="day-blk"
              :class="currentBlot ? 'is-blot' : 'is-run'"
              aria-hidden="true"
            />
            <span class="day-row-title">{{ currentTitle }}</span>
            <span class="day-row-result">{{ currentShortState }}</span>
          </div>

          <p
            v-if="currentBlot"
            class="day-row-sub"
          >
            {{ currentAttemptInfo.detail }}
            <RouterLink
              v-if="overview.current_attempt.activity_id"
              class="day-row-link"
              :to="`/activities/${overview.current_attempt.activity_id}`"
              @click="emit('openActivity', overview.current_attempt.activity_id)"
              >看这次 →</RouterLink
            >
          </p>

          <div
            v-else
            class="day-row-actions"
          >
            <RouterLink
              v-if="overview.current_attempt.activity_id"
              class="day-row-link"
              :to="`/activities/${overview.current_attempt.activity_id}`"
              @click="emit('openActivity', overview.current_attempt.activity_id)"
              >看这件事 →</RouterLink
            >
            <button
              v-if="stopPending"
              type="button"
              class="text-button attempt-stop-btn"
              :aria-disabled="stopBusy"
              :aria-busy="stopBusy"
              @click="submitStop(overview.current_attempt, $event)"
            >
              {{ stopBusy ? '正在核对停止请求…' : '核对停止请求' }}
            </button>
            <template v-else-if="currentAttemptInfo.canStop && !confirmingStop">
              <button
                ref="stopAskEl"
                type="button"
                class="text-button attempt-stop-btn"
                :aria-disabled="stopBusy"
                @click="openStopConfirm"
              >
                停下这一次
              </button>
              <span class="attempt-stop-hint">仅停下正在进行的这一轮，已发生的改动会保留。</span>
            </template>
          </div>

          <div
            v-if="currentAttemptInfo.canStop && !stopPending && confirmingStop"
            ref="stopConfirmEl"
            class="attempt-stop-confirm day-stop-confirm"
            role="region"
            aria-label="确认停下这一轮"
          >
            <p class="attempt-stop-confirm-note">
              只停下正在进行的这一轮，已经做完的部分不会撤销，确定停下吗？
            </p>
            <div class="attempt-stop-confirm-actions">
              <button
                type="button"
                class="text-button attempt-stop-confirm-yes"
                :aria-disabled="stopBusy"
                :aria-busy="stopBusy"
                @click="submitStop(overview.current_attempt, $event)"
              >
                {{ stopBusy ? '正在核对停止请求…' : '确定停下' }}
              </button>
              <button
                ref="stopCancelEl"
                type="button"
                class="text-button attempt-stop-confirm-cancel"
                :aria-disabled="stopBusy"
                @click="cancelStopConfirm"
              >
                先不停
              </button>
            </div>
          </div>

          <p
            v-if="stopReceipt"
            class="attempt-inline-note day-row-note"
            role="status"
          >
            <template v-if="stopReceipt.state === 'confirmed'">
              已确认停下这一轮（{{
                stampTime(stopReceipt.confirmed_at ?? stopReceipt.requested_at)
              }}），已发生的改动会保留。
            </template>
            <template v-else>
              已递出停止请求（{{
                stampTime(stopReceipt.requested_at)
              }}），正在等待确认停稳，尚未当作已结束。
            </template>
          </p>
          <p
            v-if="stopProblem"
            class="attempt-inline-note day-row-note is-warn"
            role="alert"
          >
            {{ stopProblem }}
          </p>
        </div>
      </li>

      <li
        v-if="showNextRow && overview.next_opportunity"
        class="day-row is-future"
      >
        <div class="day-time">
          {{ formatOpportunityMarginTime(overview.next_opportunity.due_at, overview.observed_at) }}
        </div>
        <div class="day-row-body">
          <div class="day-what">
            <span
              class="day-blk is-next"
              aria-hidden="true"
            />
            <span class="day-next-box">{{
              overview.next_opportunity.source === 'free_choice' ? '下一次空闲' : '下一次查看'
            }}</span>
            <span
              v-if="overview.next_opportunity.source !== 'free_choice' && nextTitle"
              class="day-row-result"
              >{{ nextTitle }}</span
            >
          </div>
          <p class="day-row-sub">
            {{
              overview.next_opportunity.source === 'free_choice'
                ? '到时如果没有来信或交办，米洛可以自己挑一件事，也可以歇着。'
                : '已经记好这个时间，到点再回来看看这件事。'
            }}
          </p>
        </div>
      </li>
    </ol>

    <p
      v-if="heroServiceNotice"
      class="day-service-note"
    >
      <strong
        class="policy-service-state"
        :class="`is-${heroServiceNotice.tone}`"
        >{{ heroServiceNotice.label }}</strong
      >
      <span class="policy-sep">·</span>
      <span>{{ heroServiceNotice.note }}</span>
    </p>
  </PaperSheet>
</template>
