<template>
  <div class="source-images">
    <div
      v-for="(url, index) in modelValue"
      :key="`saved-${url}`"
      class="source-image"
      data-kind="saved"
    >
      <img :src="url" :alt="`原图 ${index + 1}`" />
      <button
        type="button"
        class="source-image__remove"
        aria-label="移除原图"
        @click="removeSaved(url)"
      >
        ×
      </button>
    </div>

    <div
      v-for="(item, index) in staged"
      :key="`staged-${index}`"
      class="source-image"
      data-kind="staged"
    >
      <img :src="item.previewUrl" :alt="item.file.name" />
      <button
        type="button"
        class="source-image__remove"
        aria-label="移除原图"
        @click="removeStaged(index)"
      >
        ×
      </button>
    </div>

    <label class="source-image source-image--add" :class="{ 'is-uploading': uploading }">
      <input
        class="source-image__input"
        type="file"
        accept="image/*"
        multiple
        :disabled="uploading"
        @change="onSelect"
      />
      <span>{{ uploading ? '上传中…' : '+' }}</span>
    </label>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount } from 'vue'
import { useSourceImages } from '@/composables/useSourceImages'

/**
 * 商品原图上传控件。
 *
 * 传入 productId 时选中即上传（编辑场景）；未传时先暂存预览，
 * 由创建页在商品落库后调用 uploadStaged 统一上传。
 */
const props = defineProps<{
  modelValue: string[]
  productId?: string
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: string[]): void
}>()

const urls = computed({
  get: () => props.modelValue,
  set: (value: string[]) => emit('update:modelValue', value)
})

const { staged, uploading, stage, removeUrl, removeStaged, uploadStaged, dispose } =
  useSourceImages(urls)

async function onSelect(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  // 清空以便同一文件可再次选择
  input.value = ''
  if (files.length === 0) return
  stage(files)
  if (props.productId) {
    try {
      await uploadStaged(props.productId)
    } catch {
      // 错误提示由 axios 拦截器统一处理
    }
  }
}

function removeSaved(url: string): void {
  removeUrl(url)
}

onBeforeUnmount(dispose)

defineExpose({ uploadStaged })
</script>

<style scoped>
.source-images {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.source-image {
  position: relative;
  width: 96px;
  height: 96px;
  border: 1px solid var(--el-border-color);
  border-radius: 6px;
  overflow: hidden;
}

.source-image img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.source-image__remove {
  position: absolute;
  top: 2px;
  right: 2px;
  width: 20px;
  height: 20px;
  border: none;
  border-radius: 50%;
  background: rgba(0, 0, 0, 0.55);
  color: #fff;
  line-height: 1;
  cursor: pointer;
}

.source-image--add {
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 24px;
  color: var(--el-text-color-secondary);
  cursor: pointer;
}

.source-image--add.is-uploading {
  font-size: 13px;
  cursor: wait;
}

.source-image__input {
  display: none;
}
</style>
