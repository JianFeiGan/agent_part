import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, h } from 'vue'
import type { App } from 'vue'
import ElementPlus, { ElMessageBox } from 'element-plus'
import AssetsPage from '@/views/assets/index.vue'
import { deleteAsset, listAssets } from '@/api/assets'
import type { AssetItem } from '@/types/assets'
import { findButton, flushTasks, trackMount, unmountAll } from '@/test-utils/dom'

vi.mock('@/api/assets', () => ({
  listAssets: vi.fn(),
  deleteAsset: vi.fn()
}))

const listAssetsMock = vi.mocked(listAssets)
const deleteAssetMock = vi.mocked(deleteAsset)

function makeAsset(overrides: Partial<AssetItem> = {}): AssetItem {
  return {
    asset_id: 1,
    product_id: 'p1',
    task_id: 't1',
    asset_type: 'image',
    provider: 'dashscope',
    url: 'http://cdn/a.png',
    mime_type: 'image/png',
    file_size: 100,
    width: 512,
    height: 512,
    duration: null,
    is_mock: false,
    status: 'completed',
    created_at: '2026-09-17T00:00:00Z',
    ...overrides
  }
}

let app: App | null = null
let container: HTMLElement | null = null

async function mountPage(): Promise<HTMLElement> {
  container = document.createElement('div')
  document.body.appendChild(container)
  app = createApp({ render: () => h(AssetsPage) })
  app.use(ElementPlus)
  app.mount(container)
  await flushTasks()
  trackMount(app, container)
  return container
}

describe('资产库页面', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  afterEach(() => {
    unmountAll()
    app = null
    container = null
    document.body.innerHTML = ''
    vi.restoreAllMocks()
  })

  it('列表走真实接口，图片渲染预览、视频不渲染为图片', async () => {
    listAssetsMock.mockResolvedValue([
      makeAsset({ asset_id: 1 }),
      makeAsset({ asset_id: 2, asset_type: 'video', url: 'http://cdn/v.mp4' })
    ])

    const el = await mountPage()

    expect(listAssetsMock).toHaveBeenCalledTimes(1)
    // 只有图片资产渲染 el-image 预览
    expect(el.querySelectorAll('.el-image')).toHaveLength(1)
    expect(el.textContent).toContain('视频')
  })

  it('删除走真实接口并在成功后刷新列表', async () => {
    listAssetsMock.mockResolvedValue([makeAsset()])
    deleteAssetMock.mockResolvedValue(undefined)
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)

    const el = await mountPage()
    findButton(el, '删除')!.click()
    await flushTasks()

    expect(deleteAssetMock).toHaveBeenCalledWith(1)
    expect(listAssetsMock).toHaveBeenCalledTimes(2)
  })
})
