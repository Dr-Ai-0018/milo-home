<script setup lang="ts">
import { computed } from 'vue'
import type { AutonomousPolicy } from '../../api/activities'

const props = defineProps<{
  policy: AutonomousPolicy | null
  hasActiveAttempt: boolean
  controlBusy: boolean
  controlNotice: string
  controlProblem: string
  controlPending: 'pause' | 'resume' | null
}>()

const emit = defineEmits<{
  togglePause: [action: 'pause' | 'resume', event: MouseEvent]
}>()

const canTogglePause = computed(() => !!props.policy?.enabled)
</script>

<template>
  <section
    v-if="(canTogglePause && policy) || controlNotice || controlProblem"
    class="activities-policy-strip"
    aria-label="后续安排控制"
  >
    <div
      v-if="canTogglePause && policy"
      class="policy-control"
    >
      <button
        type="button"
        class="text-button policy-pause-btn"
        :aria-disabled="controlBusy"
        :aria-busy="controlBusy"
        @click="
          !controlBusy &&
          emit('togglePause', controlPending ?? (policy.starts_paused ? 'resume' : 'pause'), $event)
        "
      >
        <template v-if="controlBusy">正在保存…</template>
        <template v-else-if="controlPending"
          >核对上次{{ controlPending === 'pause' ? '暂停' : '恢复' }}请求</template
        >
        <template v-else>{{ policy.starts_paused ? '恢复以后的安排' : '暂停以后的安排' }}</template>
      </button>
      <span class="policy-control-hint">{{
        hasActiveAttempt
          ? '只管以后的自主安排，不打断正在做的这一轮，也不影响书信和交办。'
          : '只管以后的自主安排，不影响书信和交办。'
      }}</span>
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
