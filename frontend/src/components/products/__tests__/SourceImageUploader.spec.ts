// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, h, nextTick, ref } from 'vue'
import type { App } from 'vue'
import SourceImageUploader from '@/components/products/SourceImageUploader.vue'
import { uploadProductImage } from '@/api/products'
import { flushMicrotasks, trackMount, unmountAll } from '@/test-utils/dom'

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

function selectFiles(input: HTMLInputElement, files: File[]): void {
  Object.defineProperty(input, 'files', { value: files, configurable: true })
  input.dispatchEvent(new Event('change'))
}

describe('SourceImageUploader 商品原图', () => {
  let app: App | null = null
  let container: HTMLElement | null = null
  let model = ref<string[]>([])
  let uploader: { uploadStaged: (productId: string) => Promise<void> } | null = null

  function mount(props: { productId?: string }, initial: string[] = []): HTMLElement {
    model = ref<string[]>([...initial])
    uploader = null
    container = document.createElement('div')
    document.body.appendChild(container)
    app = createApp({
      render: () =>
        h(SourceImageUploader, {
          productId: props.productId,
          modelValue: model.value,
          'onUpdate:modelValue': (value: string[]) => {
            model.value = value
          },
          ref: (instance: unknown) => {
            uploader = instance as typeof uploader
          }
        })
    })
    app.mount(container)
    trackMount(app, container)
    return container
  }

  beforeEach(() => {
    counter = 0
    URL.createObjectURL = vi.fn(() => `blob:preview-${++counter}`) as never
    URL.revokeObjectURL = vi.fn() as never
    uploadMock.mockReset()
  })

  afterEach(() => {
    unmountAll()
    app = null
    container = null
    document.body.innerHTML = ''
    URL.createObjectURL = originalCreateObjectURL
    URL.revokeObjectURL = originalRevokeObjectURL
  })

  it('创建场景：选中文件只暂存预览，不发请求', async () => {
    const el = mount({})
    selectFiles(el.querySelector('input[type="file"]')!, [makeFile('a.png')])
    await nextTick()

    const staged = el.querySelector('.source-image[data-kind="staged"]')
    expect(staged).toBeTruthy()
    expect(staged!.querySelector('img')!.getAttribute('src')).toBe('blob:preview-1')
    expect(uploadMock).not.toHaveBeenCalled()
  })

  it('创建场景：uploadStaged 在商品创建后上传并回写 url', async () => {
    uploadMock.mockResolvedValueOnce({
      url: 'http://cdn/a.png',
      asset_id: 1,
      size: 1,
      content_type: 'image/png'
    })
    const el = mount({})
    selectFiles(el.querySelector('input[type="file"]')!, [makeFile('a.png')])
    await nextTick()

    await uploader!.uploadStaged('prod_new')
    await nextTick()

    expect(uploadMock).toHaveBeenCalledTimes(1)
    expect(uploadMock.mock.calls[0][0]).toBe('prod_new')
    expect(model.value).toEqual(['http://cdn/a.png'])
    expect(el.querySelector('.source-image[data-kind="staged"]')).toBeNull()
  })

  it('编辑场景：选中即上传，回写 url 后展示为已保存图片', async () => {
    uploadMock.mockResolvedValueOnce({
      url: 'http://cdn/b.png',
      asset_id: 2,
      size: 1,
      content_type: 'image/png'
    })
    const el = mount({ productId: 'prod_1' })
    selectFiles(el.querySelector('input[type="file"]')!, [makeFile('b.png')])
    await flushMicrotasks()
    await nextTick()

    expect(uploadMock).toHaveBeenCalledWith('prod_1', expect.any(File))
    expect(model.value).toEqual(['http://cdn/b.png'])
    expect(el.querySelector('.source-image[data-kind="saved"]')).toBeTruthy()
  })

  it('展示已有原图并可移除', async () => {
    const el = mount({}, ['http://cdn/old.png'])
    expect(el.querySelectorAll('.source-image[data-kind="saved"]')).toHaveLength(1)

    el.querySelector<HTMLButtonElement>('.source-image[data-kind="saved"] button')!.click()
    await nextTick()

    expect(model.value).toEqual([])
    expect(el.querySelector('.source-image[data-kind="saved"]')).toBeNull()
  })
})
