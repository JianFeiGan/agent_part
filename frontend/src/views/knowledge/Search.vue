<template>
  <div class="knowledge-search-page">
    <!-- 输入区 -->
    <el-card style="margin-bottom: 16px">
      <el-input
        v-model="query"
        placeholder="输入问题，检索知识库文档"
        clearable
        @keyup.enter="handleSubmit"
      >
        <template #append>
          <el-button :loading="loading" @click="handleSubmit">查询</el-button>
        </template>
      </el-input>
    </el-card>

    <!-- 检索结果 -->
    <el-card v-if="docResults.length" v-loading="loading">
      <template #header>
        <span>检索结果（{{ docResults.length }}）</span>
      </template>
      <el-timeline>
        <el-timeline-item
          v-for="r in docResults"
          :key="r.id"
          :timestamp="`score: ${(r.score * 100).toFixed(1)}%`"
        >
          <div class="result-content">{{ r.content }}</div>
          <div v-if="r.source" class="result-source">来源：{{ r.source }}</div>
        </el-timeline-item>
      </el-timeline>
    </el-card>

    <!-- 空状态 -->
    <el-card v-if="queried && !docResults.length">
      <el-empty description="暂无结果" />
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { searchKnowledge } from '@/api/knowledge'

const query = ref('')
const loading = ref(false)
const queried = ref(false)

interface ResultRow {
  id: string
  content: string
  score: number
  source: string | null
}

const docResults = ref<ResultRow[]>([])

async function handleSubmit() {
  const q = query.value.trim()
  if (!q) return

  loading.value = true
  queried.value = false
  docResults.value = []
  try {
    const res = await searchKnowledge({ query: q, top_k: 10 })
    docResults.value = res.results.map((r) => ({
      id: String(r.chunk_id),
      content: r.content,
      score: r.similarity,
      source: r.doc_title
    }))
    queried.value = true
  } catch (err) {
    console.error('知识检索失败:', err)
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.knowledge-search-page {
  padding: 20px;
}
.result-content {
  white-space: pre-wrap;
  line-height: 1.6;
}
.result-source {
  margin-top: 4px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
</style>
