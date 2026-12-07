import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import type { Ref } from 'vue'
import { useSourceImages } from '@/composables/useSourceImages'
import { uploadProductImage } from '@/api/products'

vi.mock('@/api/products', () => ({
  uploadProductImage: vi.fn()
}))

const uploadMock = vi.mocked(uploadProductImage)

let counter = 0
const originalCreateObjectURL = URL.createObjectURL
const originalRevokeObjectURL = URL.revokeObjectURL

function makeFile(name: string): File {
  return new File(['x'], name, { type: 'image/png' })
}

describe('useSourceImages 商品原图', () => {
  beforeEach(() => {
    counter = 0
    URL.createObjectURL = vi.fn(() => `blob:preview-${++counter}`) as never
    URL.revokeObjectURL = vi.fn() as never
    uploadMock.mockReset()
  })

  afterEach(() => {
    URL.createObjectURL = originalCreateObjectURL
    URL.revokeObjectURL = originalRevokeObjectURL
  })

  function setup(initial: string[] = []): {
    urls: Ref<string[]>
    images: ReturnType<typeof useSourceImages>
  } {
    const urls = ref<string[]>([...initial])
    return { urls, images: useSourceImages(urls) }
  }

  it('stage 只生成预览，不触发上传', () => {
    const { images } = setup()
    images.stage([makeFile('a.png'), makeFile('b.png')])

    expect(images.staged.value).toHaveLength(2)
    expect(images.staged.value[0].previewUrl).toBe('blob:preview-1')
    expect(uploadMock).not.toHaveBeenCalled()
  })

  it('uploadStaged 逐个上传并写入 url，上传后清空暂存', async () => {
    uploadMock
      .mockResolvedValueOnce({ url: 'http://cdn/a.png', asset_id: 1, size: 1, content_type: 'image/png' })
      .mockResolvedValueOnce({ url: 'http://cdn/b.png', asset_id: 2, size: 1, content_type: 'image/png' })
    const { urls, images } = setup(['http://cdn/existing.png'])
    images.stage([makeFile('a.png'), makeFile('b.png')])

    await images.uploadStaged('prod_1')

    expect(uploadMock).toHaveBeenCalledTimes(2)
    expect(uploadMock.mock.calls[0][0]).toBe('prod_1')
    expect(uploadMock.mock.calls[0][1].name).toBe('a.png')
    expect(urls.value).toEqual(['http://cdn/existing.png', 'http://cdn/a.png', 'http://cdn/b.png'])
    expect(images.staged.value).toHaveLength(0)
    expect(images.uploading.value).toBe(false)
  })

  it('后端正去重返回相同 url 时不重复写入', async () => {
    uploadMock.mockResolvedValue({
      url: 'http://cdn/a.png',
      asset_id: 1,
      size: 1,
      content_type: 'image/png'
    })
    const { urls, images } = setup(['http://cdn/a.png'])
    images.stage([makeFile('a.png')])

    await images.uploadStaged('prod_1')

    expect(urls.value).toEqual(['http://cdn/a.png'])
  })

  it('上传失败时移除失败项并向上抛错，由拦截器统一提示', async () => {
    uploadMock.mockRejectedValueOnce(new Error('格式不支持'))
    const { urls, images } = setup()
    images.stage([makeFile('bad.gif'), makeFile('ok.png')])

    await expect(images.uploadStaged('prod_1')).rejects.toThrow('格式不支持')

    expect(urls.value).toEqual([])
    expect(images.staged.value).toHaveLength(1)
    expect(images.staged.value[0].file.name).toBe('ok.png')
    expect(images.uploading.value).toBe(false)
  })

  it('删除已有图片与暂存图片，并释放预览地址', () => {
    const { urls, images } = setup(['http://cdn/a.png'])
    images.stage([makeFile('b.png')])

    images.removeUrl('http://cdn/a.png')
    images.removeStaged(0)

    expect(urls.value).toEqual([])
    expect(images.staged.value).toHaveLength(0)
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:preview-1')
  })

  it('dispose 释放所有暂存预览', () => {
    const { images } = setup()
    images.stage([makeFile('a.png'), makeFile('b.png')])

    images.dispose()

    expect(images.staged.value).toHaveLength(0)
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2)
  })
})
