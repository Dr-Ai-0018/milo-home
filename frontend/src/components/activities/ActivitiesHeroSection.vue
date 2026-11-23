<script setup lang="ts">
import { computed } from 'vue'
import type {
  AutonomousAttempt,
  AutonomousOverview,
  AutonomousStopReceipt,
} from '../../api/activities'
import {
  describeOverviewHeadline,
  describePublicationPolicy,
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
  stopBusy: boolean
  stopReceipt: AutonomousStopReceipt | null
  stopProblem: string
}>()

const emit = defineEmits<{
  reload: []
  togglePause: [action: 'pause' | 'resume']
  stopCurrent: [attempt: AutonomousAttempt]
  openActivity: [activityId: string]
}>()

const headline = computed(() => describeOverviewHeadline(props.overview, props.nowSeconds))
const serviceInfo = computed(() => describeServiceStatus(props.overview.service, props.nowSeconds))
const currentAttemptInfo = computed(() =>
  props.overview.current_attempt
    ? describeAttemptStatus(props.overview.current_attempt, props.nowSeconds)
    : null,
)
const policySummary = computed(() => describePublicationPolicy(props.overview.policy))
const canTogglePause = computed(() => !!props.overview.policy?.enabled)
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
        :disabled="loading"
        @click="emit('reload')"
      >
        {{ loading ? '正在核对…' : '再看一眼' }}
      </button>
    </div>
    <h2
      id="activities-now-title"
      class="activities-hero-title"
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
        v-if="currentAttemptInfo.canStop"
        type="button"
        class="text-button attempt-stop-btn"
        :disabled="stopBusy"
        @click="emit('stopCurrent', overview.current_attempt)"
      >
        {{ stopBusy ? '正在递出停止请求…' : '停下这一次' }}
      </button>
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
    class="activities-policy-strip"
    aria-label="活动服务与后续安排控制"
  >
    <div class="policy-facts">
      <p class="policy-line">
        <strong
          class="policy-service-state"
          :class="`is-${serviceInfo.tone}`"
          >{{ serviceInfo.label }}</strong
        >
        <span class="policy-sep">·</span>
        <span>{{ serviceInfo.note }}</span>
      </p>
      <p
        v-if="overview.policy"
        class="policy-line is-muted"
      >
        <span>{{ policySummary }}</span>
      </p>
      <p
        v-if="overview.policy?.purpose"
        class="policy-purpose"
      >
        授权范围：{{ overview.policy.purpose }}
      </p>
    </div>

    <div
      v-if="canTogglePause && overview.policy"
      class="policy-control"
    >
      <button
        type="button"
        class="text-button policy-pause-btn"
        :disabled="controlBusy"
        @click="emit('togglePause', overview.policy.starts_paused ? 'resume' : 'pause')"
      >
        <template v-if="controlBusy">正在保存…</template>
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
