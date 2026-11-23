<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { activitiesApi } from '../../api/activities'
import type { AutonomousFile, AutonomousFilePage } from '../../api/activities'
import { explain } from '../../api/client'
import { usePrivateSession } from '../../composables/usePrivateSession'
import { formatBytes } from '../../utils/work'

const props = defineProps<{
  attemptId: string
  attemptSequence: number
  filesPage: AutonomousFilePage | null
  filesLoading: boolean
  filesProblem: string
}>()

const emit = defineEmits<{ retry: [] }>()

const session = usePrivateSession()
const fileList = computed(() => props.filesPage?.files ?? [])
const selectedIds = ref<string[]>([])
const downloadingId = ref<string | null>(null)
const archiveBusy = ref(false)
const downloadProblem = ref('')

watch(
  () => props.attemptId,
  () => {
    selectedIds.value = []
    downloadingId.value = null
    archiveBusy.value = false
    downloadProblem.value = ''
  },
)

function toggleSelected(fileId: string) {
  if (selectedIds.value.includes(fileId)) {
    selectedIds.value = selectedIds.value.filter((id) => id !== fileId)
  } else {
    selectedIds.value = [...selectedIds.value, fileId]
  }
}

async function downloadSingle(file: AutonomousFile) {
  if (downloadingId.value || archiveBusy.value) return
  downloadingId.value = file.id
  downloadProblem.value = ''
  try {
    await activitiesApi.downloadFile(props.attemptId, file.id, file.filename, session.signal())
  } catch (error) {
    downloadProblem.value = explain(error)
  } finally {
    downloadingId.value = null
  }
}

async function downloadArchive(ids: string[] | null) {
  if (downloadingId.value || archiveBusy.value) return
  archiveBusy.value = true
  downloadProblem.value = ''
  const fallback =
    ids === null ? `activity-${props.attemptSequence}-all.zip` : `activity-selected.zip`
  try {
    await activitiesApi.downloadArchive(props.attemptId, ids, fallback, session.signal())
  } catch (error) {
    downloadProblem.value = explain(error)
  } finally {
    archiveBusy.value = false
  }
}
</script>

<template>
  <div class="attempt-section">
    <div class="attempt-section-head">
      <h3 class="attempt-section-title">留下的文件</h3>
      <div
        v-if="fileList.length > 1"
        class="attempt-file-bulk"
      >
        <button
          v-if="selectedIds.length > 0"
          type="button"
          class="text-button"
          :disabled="archiveBusy || !!downloadingId"
          @click="downloadArchive(selectedIds)"
        >
          {{ archiveBusy ? '正在打包…' : `打包下载选中（${selectedIds.length}）` }}
        </button>
        <button
          type="button"
          class="text-button"
          :disabled="archiveBusy || !!downloadingId"
          @click="downloadArchive(null)"
        >
          {{ archiveBusy ? '正在打包…' : '全部打包下载' }}
        </button>
      </div>
    </div>

    <div
      v-if="filesProblem"
      class="attempt-section-alert"
      role="alert"
    >
      <p>{{ filesProblem }}</p>
      <button
        type="button"
        class="text-button"
        :disabled="filesLoading"
        @click="emit('retry')"
      >
        {{ filesLoading ? '正在重试…' : '重新读取文件列表' }}
      </button>
    </div>
    <p
      v-else-if="filesLoading && !filesPage"
      class="attempt-muted"
      role="status"
    >
      正在读取文件列表…
    </p>
    <ul
      v-else-if="filesPage?.state === 'available' && fileList.length"
      class="sealed-file-list"
    >
      <li
        v-for="file in fileList"
        :key="file.id"
        class="sealed-file-card"
      >
        <label
          v-if="fileList.length > 1"
          class="sealed-file-check"
        >
          <input
            type="checkbox"
            :checked="selectedIds.includes(file.id)"
            :aria-label="`选中文件 ${file.filename}`"
            @change="toggleSelected(file.id)"
          />
        </label>
        <div class="sealed-file-meta">
          <span class="sealed-file-name">{{ file.filename }}</span>
          <span class="sealed-file-size">{{ formatBytes(file.size_bytes) }}</span>
        </div>
        <button
          type="button"
          class="text-button sealed-file-dl"
          :disabled="downloadingId === file.id || archiveBusy"
          @click="downloadSingle(file)"
        >
          {{ downloadingId === file.id ? '正在下载…' : '下载' }}
        </button>
      </li>
    </ul>
    <p
      v-else-if="filesPage?.state === 'none'"
      class="attempt-muted"
    >
      这次没有产出交付文件。
    </p>
    <p
      v-else-if="filesPage?.state === 'pending'"
      class="attempt-muted"
    >
      尚未封存交付文件。
    </p>
    <p
      v-else
      class="attempt-muted"
    >
      当前没有可下载的封存文件。
    </p>
    <p
      v-if="downloadProblem"
      class="attempt-inline-note is-warn"
      role="alert"
    >
      {{ downloadProblem }}
    </p>
  </div>
</template>
