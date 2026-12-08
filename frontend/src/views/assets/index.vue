<template>
  <div class="assets-page">
    <!-- 筛选栏 -->
    <el-card class="filter-card">
      <div class="filter-bar">
        <el-input v-model="filters.product_id" placeholder="商品 ID" clearable style="width: 180px" @keyup.enter="load" />
        <el-input v-model="filters.task_id" placeholder="任务 ID" clearable style="width: 180px" @keyup.enter="load" />
        <el-select v-model="filters.asset_type" placeholder="资产类型" clearable style="width: 140px">
          <el-option label="图片" value="image" />
          <el-option label="视频" value="video" />
          <el-option label="文档" value="document" />
        </el-select>
        <el-button :loading="loading" @click="load">查询</el-button>
      </div>
    </el-card>

    <!-- 资产列表 -->
    <el-card>
      <el-table :data="assets" v-loading="loading" stripe>
        <el-table-column label="预览" width="90">
          <template #default="{ row }">
            <el-image
              v-if="row.asset_type !== 'video'"
              :src="row.url"
              :preview-src-list="[row.url]"
              fit="cover"
              style="width: 60px; height: 60px; border-radius: 4px"
            />
            <el-tag v-else>视频</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="asset_id" label="ID" width="80" />
        <el-table-column prop="asset_type" label="类型" width="90">
          <template #default="{ row }">
            <el-tag :type="typeTag(row.asset_type)">{{ typeLabel(row.asset_type) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="product_id" label="商品" width="150" />
        <el-table-column prop="task_id" label="任务" width="150" />
        <el-table-column prop="provider" label="来源" width="100" />
        <el-table-column prop="status" label="状态" width="90" />
        <el-table-column prop="created_at" label="创建时间" show-overflow-tooltip />
        <el-table-column label="操作" width="90" fixed="right">
          <template #default="{ row }">
            <el-button link type="danger" @click="handleDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && !assets.length" description="暂无资产" />
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listAssets, deleteAsset } from '@/api/assets'
import type { AssetItem } from '@/types/assets'

const loading = ref(false)
const assets = ref<AssetItem[]>([])

const filters = reactive<{ product_id?: string; task_id?: string; asset_type?: string }>({
  product_id: undefined,
  task_id: undefined,
  asset_type: undefined
})

const typeTag = (t: string) => (t === 'image' ? 'primary' : t === 'video' ? 'warning' : 'info')
const typeLabel = (t: string) => ({ image: '图片', video: '视频', document: '文档' }[t] || t)

async function load() {
  loading.value = true
  try {
    assets.value = await listAssets({
      product_id: filters.product_id || undefined,
      task_id: filters.task_id || undefined,
      asset_type: (filters.asset_type as AssetItem['asset_type']) || undefined
    })
  } catch (err) {
    // 错误提示已由全局拦截器统一处理
    console.error('加载资产失败:', err)
  } finally {
    loading.value = false
  }
}

async function handleDelete(row: AssetItem) {
  try {
    await ElMessageBox.confirm(`确定删除资产 ${row.asset_id}？`, '提示', { type: 'warning' })
    await deleteAsset(row.asset_id)
    ElMessage.success('删除成功')
    load()
  } catch {
    // 用户取消
  }
}

onMounted(load)
</script>

<style scoped>
.assets-page { padding: 20px; }
.filter-card { margin-bottom: 16px; }
.filter-bar { display: flex; gap: 12px; align-items: center; }
</style>
