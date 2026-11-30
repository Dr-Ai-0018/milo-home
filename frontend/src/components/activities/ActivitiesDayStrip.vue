<script setup lang="ts">
import { computed } from 'vue'
import type { Schedule } from '../../api/client'
import type { AutonomousAttempt, AutonomousOpportunity } from '../../api/activities'
import { handCopy } from '../../theme/handCopy'
import {
  attemptStripMark,
  buildScheduleStrip,
  nextOpportunityStripMark,
  nowIndicatorPct,
} from '../../utils/activityDayPage'

const props = defineProps<{
  schedule: Schedule | null
  observedAt: number
  currentAttempt: AutonomousAttempt | null
  nextOpportunity: AutonomousOpportunity | null
  paused: boolean
  stale: boolean
  notEnabled: boolean
  faulted: boolean
}>()

const stripWindows = computed(() => buildScheduleStrip(props.schedule))
const nowPct = computed(() => nowIndicatorPct(props.observedAt))
const pauseTapeLeftPct = computed(() => Math.max(18, Math.min(68, nowPct.value)))
const currentMark = computed(() =>
  props.notEnabled ? null : attemptStripMark(props.currentAttempt, props.observedAt),
)
const nextMark = computed(() =>
  props.notEnabled || props.paused || props.faulted
    ? null
    : nextOpportunityStripMark(props.nextOpportunity, props.observedAt),
)
</script>

<template>
  <div
    class="day-strip-wrap"
    aria-hidden="true"
  >
    <div class="day-strip">
      <div class="day-strip-base" />
      <div
        v-for="win in stripWindows"
        :key="win.key"
        class="day-win"
        :class="{ 'is-down': win.phase === 'winding_down' }"
        :style="{ left: `${win.leftPct}%`, width: `${win.widthPct}%` }"
      />
      <div
        v-if="currentMark"
        class="day-mark"
        :class="`is-${currentMark.kind}`"
        :style="{ left: `${currentMark.leftPct}%`, width: `${currentMark.widthPct}%` }"
      />
      <div
        v-if="nextMark"
        class="day-mark is-next"
        :style="{ left: `${nextMark.leftPct}%`, width: `${nextMark.widthPct}%` }"
      />
      <div
        class="day-now"
        :style="{ left: `${nowPct}%` }"
      />
      <div
        v-if="paused && !stale"
        class="day-pause-tape"
        :style="{ left: `${pauseTapeLeftPct}%` }"
      >
        <span>{{ handCopy.dayPagePaused }}</span>
      </div>
    </div>
    <div class="day-ticks">
      <span style="left: 0%">0</span>
      <span style="left: 25%">6</span>
      <span style="left: 50%">12</span>
      <span style="left: 75%">18</span>
      <span style="left: 100%">24</span>
    </div>
  </div>
</template>
