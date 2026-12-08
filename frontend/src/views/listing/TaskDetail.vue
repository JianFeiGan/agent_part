<template>
  <div class="task-detail">
    <el-card>
      <template #header>
        <div class="card-header">
          <span>任务详情 #{{ taskId }}</span>
          <el-button @click="$router.push({ name: 'ListingTaskList' })">
            返回列表
          </el-button>
        </div>
      </template>

      <el-descriptions :column="2" border v-if="task">
        <el-descriptions-item label="任务ID">{{ task.task_id }}</el-descriptions-item>
        <el-descriptions-item label="商品SKU">{{ task.product_sku }}</el-descriptions-item>
        <el-descriptions-item label="状态">
          <el-tag :type="statusType(task.status)">{{ task.status }}</el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="目标平台">
          <el-tag
            v-for="p in task.target_platforms"
            :key="p"
            size="small"
            style="margin-right: 4px"
          >
            {{ p }}
          </el-tag>
        </el-descriptions-item>
      </el-descriptions>

      <el-alert
        v-if="blockedPlatforms.length"
        class="blocked-alert"
        type="error"
        show-icon
        :closable="false"
        :title="`被阻断平台：${blockedPlatforms.join('、')}`"
        description="这些平台未通过合规检查，需人工审核后放行推送。"
      />
    </el-card>

    <!-- 合规报告 -->
    <el-card v-if="complianceReports" style="margin-top: 20px">
      <template #header>
        <div class="card-header">
          <span>合规报告</span>
          <el-button v-if="isReviewing" type="warning" @click="releaseDialogVisible = true">
            审核通过并推送
          </el-button>
        </div>
      </template>

      <el-tabs>
        <el-tab-pane
          v-for="(report, platform) in complianceReports"
          :key="platform"
          :label="platform.toUpperCase()"
        >
          <el-alert
            :title="`整体结果: ${report.overall.toUpperCase()}`"
            :type="
              report.overall === 'pass'
                ? 'success'
                : report.overall === 'fail'
                  ? 'error'
                  : 'warning'
            "
            show-icon
            :closable="false"
            style="margin-bottom: 16px"
          />

          <el-table
            :data="report.text_issues"
            v-if="report.text_issues.length"
            style="margin-bottom: 16px"
          >
            <el-table-column prop="severity" label="严重度" width="80">
              <template #default="{ row }">
                <el-tag
                  :type="row.severity === 'fail' ? 'danger' : 'warning'"
                  size="small"
                >
                  {{ row.severity }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="rule" label="规则" width="100" />
            <el-table-column prop="field" label="字段" width="100" />
            <el-table-column prop="message" label="问题描述" />
            <el-table-column prop="suggestion" label="建议" />
          </el-table>

          <el-table
            :data="report.image_issues"
            v-if="report.image_issues.length"
          >
            <el-table-column prop="severity" label="严重度" width="80">
              <template #default="{ row }">
                <el-tag
                  :type="row.severity === 'fail' ? 'danger' : 'warning'"
                  size="small"
                >
                  {{ row.severity }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="rule" label="规则" width="100" />
            <el-table-column prop="field" label="字段" />
            <el-table-column prop="message" label="问题描述" />
          </el-table>

          <div v-if="report.forbidden_words?.length">
            <h4>禁词检测</h4>
            <el-tag
              v-for="word in report.forbidden_words"
              :key="word"
              type="danger"
              style="margin-right: 4px"
            >
              {{ word }}
            </el-tag>
          </div>

          <el-empty
            v-if="
              !report.text_issues.length &&
              !report.image_issues.length &&
              !report.forbidden_words?.length
            "
            description="全部通过"
          />
        </el-tab-pane>
      </el-tabs>
    </el-card>

    <!-- 推送结果 -->
    <el-card v-if="pushResults" style="margin-top: 20px">
      <template #header>
        <span>推送结果</span>
      </template>
      <el-table :data="pushResults">
        <el-table-column prop="platform" label="平台" width="100" />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="row.success ? 'success' : 'danger'">
              {{ row.success ? '成功' : '失败' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="listing_id" label="刊登ID" />
        <el-table-column prop="url" label="链接">
          <template #default="{ row }">
            <a v-if="row.url" :href="row.url" target="_blank">{{ row.url }}</a>
            <span v-else>-</span>
          </template>
        </el-table-column>
        <el-table-column prop="error" label="错误信息" />
      </el-table>
    </el-card>

    <!-- 人工放行：被阻断平台仍需用户明确确认 -->
    <el-dialog v-model="releaseDialogVisible" title="人工放行并推送" width="480px">
      <p>以下平台未通过合规检查：</p>
      <div class="blocked-tags">
        <el-tag v-for="p in blockedPlatforms" :key="p" type="danger">{{ p }}</el-tag>
      </div>
      <p class="release-warning">
        放行后仍会将这些平台的商品推送至渠道，请确认已完成人工审核。
      </p>
      <template #footer>
        <el-button :disabled="releasing" @click="releaseDialogVisible = false">取消</el-button>
        <el-button type="danger" :loading="releasing" @click="confirmRelease">
          确认放行并推送
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  getComplianceReport,
  getPushResults,
  listTasks,
  resumePush,
} from '@/api/listing'
import type {
  ComplianceReportResponse,
  Platform,
  PushResultResponse,
  ListingTaskResponse,
} from '@/types/listing'

const route = useRoute()
const taskId = Number(route.params.id)
const task = ref<ListingTaskResponse | null>(null)
const complianceReports = ref<Record<string, ComplianceReportResponse> | null>(
  null
)
const pushResults = ref<PushResultResponse[] | null>(null)

const releaseDialogVisible = ref(false)
const releasing = ref(false)

const isReviewing = computed(() => task.value?.status === 'reviewing')

/** 合规结论为 fail 的平台，来源于后端报告而非前端推断。 */
const blockedPlatforms = computed<Platform[]>(() => {
  const reports = complianceReports.value
  if (!reports) return []
  return Object.entries(reports)
    .filter(([, report]) => report.overall === 'fail')
    .map(([platform]) => platform as Platform)
})

const statusType = (status: string): string => {
  const map: Record<string, string> = {
    completed: 'success',
    published: 'success',
    reviewing: 'info',
    pending: 'warning',
    failed: 'danger',
    partial: 'warning',
  }
  return map[status] || 'info'
}

onMounted(loadDetail)

async function loadDetail(): Promise<void> {
  // 获取任务详情
  try {
    const tasksRes = await listTasks()
    task.value = tasksRes.data.data.find((t) => t.task_id === taskId) || null
  } catch {
    console.error('加载刊登任务详情失败')
  }

  // 获取合规报告
  try {
    const compRes = await getComplianceReport(taskId)
    complianceReports.value = compRes.data.data
  } catch {
    // 无合规报告
  }

  // 获取推送结果
  try {
    const pushRes = await getPushResults(taskId)
    pushResults.value = pushRes.data.data
  } catch {
    // 无推送结果
  }
}

/** 人工放行被阻断平台并推送（后端要求显式人工批准）。 */
async function confirmRelease(): Promise<void> {
  releasing.value = true
  try {
    const platforms = blockedPlatforms.value
    await resumePush(taskId, platforms.length ? { platforms } : undefined)
    ElMessage.success('已放行并推送')
    releaseDialogVisible.value = false
    await loadDetail()
  } catch {
    // 错误提示由 axios 拦截器统一处理
  } finally {
    releasing.value = false
  }
}
</script>

<style scoped>
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.blocked-alert {
  margin-top: 12px;
}
.blocked-tags {
  display: flex;
  gap: 4px;
  margin-bottom: 8px;
}
.release-warning {
  color: var(--el-color-danger);
  font-size: 13px;
}
</style>
