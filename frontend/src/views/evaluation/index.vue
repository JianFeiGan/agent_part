<template>
  <div class="evaluation-page">
    <!-- 工具栏 -->
    <el-card class="toolbar">
      <div class="toolbar-row">
        <span class="toolbar-label">统计周期：</span>
        <el-select v-model="days" style="width: 120px" @change="loadAll">
          <el-option v-for="n in [7, 14, 30, 90]" :key="n" :label="`近 ${n} 天`" :value="n" />
        </el-select>
        <el-button :loading="loading" @click="loadAll">刷新</el-button>
      </div>
    </el-card>

    <!-- 命中率指标 -->
    <el-card style="margin-bottom: 16px">
      <template #header><span>检索命中率</span></template>
      <el-row :gutter="16" v-if="hitRate">
        <el-col :span="6">
          <div class="metric">
            <div class="metric-value">{{ hitRate.unique_chunks_hit }}/{{ hitRate.total_retrievals }}</div>
            <div class="metric-label">唯一命中分块</div>
          </div>
        </el-col>
        <el-col :span="6">
          <div class="metric">
            <div class="metric-value">{{ hitRate.unique_docs_hit }}</div>
            <div class="metric-label">唯一命中文档</div>
          </div>
        </el-col>
        <el-col :span="6">
          <div class="metric">
            <div class="metric-value">{{ hitRate.avg_results_per_query.toFixed(1) }}</div>
            <div class="metric-label">平均结果数/查询</div>
          </div>
        </el-col>
        <el-col :span="6">
          <div class="metric">
            <div class="metric-value">{{ period }}</div>
            <div class="metric-label">统计周期</div>
          </div>
        </el-col>
      </el-row>
    </el-card>

    <!-- 对比分析 -->
    <el-card style="margin-bottom: 16px">
      <template #header><span>RAG / 非 RAG 对比</span></template>
      <el-form inline>
        <el-form-item label="任务 ID">
          <el-input v-model="compareForm.task_id" placeholder="可选" clearable style="width: 200px" />
        </el-form-item>
        <el-form-item>
          <el-button :loading="comparing" @click="handleCompare">开始对比</el-button>
        </el-form-item>
      </el-form>
      <el-alert
        v-if="compareResult"
        :title="`质量提升：${improvementText}`"
        type="success"
        :closable="false"
        style="margin-top: 8px"
      />
      <el-table v-if="compareResult" :data="compareResult" style="margin-top: 12px">
        <el-table-column prop="metric" label="指标" />
        <el-table-column prop="rag" label="RAG" />
        <el-table-column prop="nonRag" label="非 RAG" />
      </el-table>
    </el-card>

    <!-- 优化建议 -->
    <el-card>
      <template #header><span>优化建议</span></template>
      <ul v-if="suggestions.length" class="suggestion-list">
        <li v-for="(s, i) in suggestions" :key="i">{{ s }}</li>
      </ul>
      <el-empty v-else description="暂无优化建议" />
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import {
  getHitRate,
  getEvaluationReport,
  getOptimizeSuggestions,
  compareStrategies
} from '@/api/evaluation'
import type {
  ComparisonResponse,
  HitRateResponse,
  EvaluationReportResponse
} from '@/types/evaluation'

const loading = ref(false)
const comparing = ref(false)
const days = ref(7)

const hitRate = ref<HitRateResponse | null>(null)
const period = ref('')
const suggestions = ref<string[]>([])
const compareForm = ref<{ task_id?: string }>({})
const compareResult = ref<{ metric: string; rag: string; nonRag: string }[]>([])
const generated_at = ref('')

const comp = ref<ComparisonResponse | null>(null)

const improvementText = computed(() => {
  const q = comp.value?.improvement?.quality_score
  return q !== undefined ? `${q > 0 ? '+' : ''}${q.toFixed(2)}` : '—'
})

/** 加载命中率、报告与优化建议 */
async function loadAll() {
  loading.value = true
  try {
    const [hr, report, sug] = await Promise.all([
      getHitRate({ days: days.value }),
      getEvaluationReport({ days: days.value }),
      getOptimizeSuggestions()
    ])
    hitRate.value = hr
    period.value = hr.period
    generated_at.value = (report as EvaluationReportResponse).generated_at
    suggestions.value = sug
  } catch (err) {
    console.error('加载评估数据失败:', err)
  } finally {
    loading.value = false
  }
}

/** 执行 RAG / 非 RAG 对比 */
async function handleCompare() {
  comparing.value = true
  try {
    const res = await compareStrategies({ task_id: compareForm.value.task_id || undefined })
    comp.value = res
    const entry = (k: string, label: string) => ({
      metric: label,
      rag: String(res.rag_stats[k] ?? '—'),
      nonRag: String(res.non_rag_stats[k] ?? '—')
    })
    compareResult.value = [
      entry('quality_score', '质量分'),
      entry('hit_rate', '命中率'),
      entry('latency', '延迟(ms)')
    ]
  } catch (err) {
    console.error('对比失败:', err)
  } finally {
    comparing.value = false
  }
}

onMounted(loadAll)
</script>

<style scoped>
.evaluation-page { padding: 20px; }
.toolbar { margin-bottom: 16px; }
.toolbar-row { display: flex; align-items: center; gap: 12px; }
.toolbar-label { color: var(--el-text-color-secondary); }
.metric { text-align: center; padding: 12px 0; }
.metric-value { font-size: 24px; font-weight: 600; color: var(--el-color-primary); }
.metric-label { margin-top: 4px; color: var(--el-text-color-secondary); font-size: 13px; }
.suggestion-list { padding-left: 20px; line-height: 2; }
</style>
