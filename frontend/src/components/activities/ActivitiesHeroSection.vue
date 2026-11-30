<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import type {
  AutonomousAttempt,
  AutonomousOverview,
  AutonomousStopReceipt,
} from '../../api/activities'
import {
  describeOverviewHeadline,
  describeServiceStatus,
  observedClockLabel,
} from '../../utils/activities'
import { describeAttemptStatus } from '../../utils/activityAttempt'
import { stampTime } from '../../utils/time'

const props = defineProps<{
  overview: AutonomousOverview
  nowSeconds: number
  loading: boolean
  controlBusy: boolean
  controlNotice: string
  controlProblem: string
  controlPending: 'pause' | 'resume' | null
  stopBusy: boolean
  stopReceipt: AutonomousStopReceipt | null
  stopProblem: string
  stopPending: boolean
}>()

const emit = defineEmits<{
  reload: [event: MouseEvent]
  togglePause: [action: 'pause' | 'resume', event: MouseEvent]
  stopCurrent: [attempt: AutonomousAttempt, event: MouseEvent]
  openActivity: [activityId: string]
}>()

const confirmingStop = ref(false)
const stopAskEl = ref<HTMLButtonElement | null>(null)
const stopCancelEl = ref<HTMLButtonElement | null>(null)
const stopConfirmEl = ref<HTMLElement | null>(null)

const headline = computed(() =>
  describeOverviewHeadline(props.overview, props.nowSeconds, props.stopReceipt),
)
const serviceInfo = computed(() => describeServiceStatus(props.overview.service, props.nowSeconds))
const currentAttemptInfo = computed(() =>
  props.overview.current_attempt
    ? describeAttemptStatus(props.overview.current_attempt, props.nowSeconds, props.stopReceipt)
    : null,
)
const canTogglePause = computed(() => !!props.overview.policy?.enabled)
// 真需要处理的状态（开启政策但定时未开、或记录未知/过期且总览未过期、或故障但被运行中覆盖）留在首屏提示；
// 正常配置说明降级放到「自选的事」下方。
const heroServiceNotice = computed(() => {
  if (headline.value.overviewExpired) return null
  if (serviceInfo.value.tone === 'warn') {
    return props.overview.current_attempt ? serviceInfo.value : null
  }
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
  <section
    class="activities-hero"
    :class="`is-${headline.tone}`"
    aria-labelledby="activities-now-title"
  >
    <div class="activities-hero-meta">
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
    <h2
      id="activities-now-title"
      class="activities-hero-title"
      tabindex="-1"
    >
      {{ headline.title }}
    </h2>
    <p class="activities-hero-body">{{ headline.body }}</p>
    <p
      v-if="headline.aside"
      class="activities-hand-aside"
    >
      {{ headline.aside }}
    </p>

    <div
      v-if="overview.current_attempt && currentAttemptInfo"
      class="activities-current-bar"
    >
      <RouterLink
        v-if="overview.current_attempt.activity_id"
        class="activities-current-link"
        :to="`/activities/${overview.current_attempt.activity_id}`"
        @click="emit('openActivity', overview.current_attempt.activity_id)"
        >查看这件事的详细记录 →</RouterLink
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
      <template v-else-if="currentAttemptInfo.canStop">
        <button
          v-if="!confirmingStop"
          ref="stopAskEl"
          type="button"
          class="text-button attempt-stop-btn"
          :aria-disabled="stopBusy"
          @click="openStopConfirm"
        >
          停下这一次
        </button>
        <span
          v-if="!confirmingStop"
          class="attempt-stop-hint"
          >仅停下正在进行的这一轮，已发生的改动会保留。</span
        >
      </template>
    </div>

    <div
      v-if="
        overview.current_attempt && currentAttemptInfo?.canStop && !stopPending && confirmingStop
      "
      ref="stopConfirmEl"
      class="attempt-stop-confirm"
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
      class="attempt-inline-note"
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
      class="attempt-inline-note is-warn"
      role="alert"
    >
      {{ stopProblem }}
    </p>
  </section>

  <section
    v-if="
      heroServiceNotice || (canTogglePause && overview.policy) || controlNotice || controlProblem
    "
    class="activities-policy-strip"
    aria-label="后续安排控制与状态提示"
  >
    <p
      v-if="heroServiceNotice"
      class="policy-line"
    >
      <strong
        class="policy-service-state"
        :class="`is-${heroServiceNotice.tone}`"
        >{{ heroServiceNotice.label }}</strong
      >
      <span class="policy-sep">·</span>
      <span>{{ heroServiceNotice.note }}</span>
    </p>

    <div
      v-if="canTogglePause && overview.policy"
      class="policy-control"
    >
      <button
        type="button"
        class="text-button policy-pause-btn"
        :aria-disabled="controlBusy"
        :aria-busy="controlBusy"
        @click="
          !controlBusy &&
          emit(
            'togglePause',
            controlPending ?? (overview.policy.starts_paused ? 'resume' : 'pause'),
            $event,
          )
        "
      >
        <template v-if="controlBusy">正在保存…</template>
        <template v-else-if="controlPending"
          >核对上次{{ controlPending === 'pause' ? '暂停' : '恢复' }}请求</template
        >
        <template v-else>{{
          overview.policy.starts_paused ? '恢复以后的安排' : '暂停以后的安排'
        }}</template>
      </button>
      <span class="policy-control-hint"
        >只管以后的自主安排，不打断正在做的这一轮，也不影响书信和交办。</span
      >
    </div>
    <p
      v-if="controlNotice"
      class="attempt-inline-note"
      role="status"
    >
      {{ controlNotice }}
    </p>
    <p
      v-if="controlProblem"
      class="attempt-inline-note is-warn"
      role="alert"
    >
      {{ controlProblem }}
    </p>
  </section>
</template>
