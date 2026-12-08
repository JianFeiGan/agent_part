/**
 * 商品原图（Source Image）上传逻辑。
 *
 * 原图是视觉生成的参考输入，不是工作流产物。商品创建前尚无 product_id，
 * 因此文件先暂存为本地预览，待商品创建成功后再调用 uploadStaged 落库。
 */
import { ref } from 'vue'
import type { Ref } from 'vue'
import { uploadProductImage } from '@/api/products'
import type { UploadedProductImage } from '@/types/product'

export interface StagedImage {
  file: File
  /** 本地 object URL，仅用于表单预览 */
  previewUrl: string
}

export interface SourceImages {
  staged: Ref<StagedImage[]>
  uploading: Ref<boolean>
  stage: (files: File[]) => void
  removeUrl: (url: string) => void
  removeStaged: (index: number) => void
  uploadStaged: (productId: string) => Promise<void>
  dispose: () => void
}

export function useSourceImages(urls: Ref<string[]>): SourceImages {
  const staged = ref<StagedImage[]>([])
  const uploading = ref(false)

  /** 暂存文件并生成预览，不发请求。 */
  function stage(files: File[]): void {
    for (const file of files) {
      staged.value.push({ file, previewUrl: URL.createObjectURL(file) })
    }
  }

  /** 从已保存的 url 列表中移除。 */
  function removeUrl(url: string): void {
    urls.value = urls.value.filter((item) => item !== url)
  }

  /** 移除暂存文件并释放预览地址。 */
  function removeStaged(index: number): void {
    const [removed] = staged.value.splice(index, 1)
    if (removed) URL.revokeObjectURL(removed.previewUrl)
  }

  /** 释放全部暂存预览（组件卸载时调用）。 */
  function dispose(): void {
    for (const item of staged.value) URL.revokeObjectURL(item.previewUrl)
    staged.value = []
  }

  /**
   * 将暂存文件逐个上传到指定商品，成功后将 url 追加到列表。
   *
   * 逐张上传以保持顺序；后端按 SHA256 去重，相同 url 不重复追加。
   * 失败时移除该暂存项并向上抛错，提示统一交给 axios 拦截器。
   */
  async function uploadStaged(productId: string): Promise<void> {
    if (staged.value.length === 0) return
    uploading.value = true
    try {
      while (staged.value.length > 0) {
        const item = staged.value[0]
        let result: UploadedProductImage
        try {
          result = await uploadProductImage(productId, item.file)
        } catch (error) {
          removeStaged(0)
          throw error
        }
        URL.revokeObjectURL(item.previewUrl)
        staged.value.shift()
        if (!urls.value.includes(result.url)) urls.value = [...urls.value, result.url]
      }
    } finally {
      uploading.value = false
    }
  }

  return { staged, uploading, stage, removeUrl, removeStaged, uploadStaged, dispose }
}
