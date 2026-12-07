// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, h } from 'vue'
import type { App } from 'vue'
import ElementPlus from 'element-plus'
import TaskDetail from '@/views/listing/TaskDetail.vue'
import {
  getComplianceReport,
  getPushResults,
  listTasks,
  resumePush
} from '@/api/listing'
import type { ComplianceReportResponse, ListingTaskResponse } from '@/types/listing'
import { findButton, flushTasks, trackMount, unmountAll } from '@/test-utils/dom'

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '5' } })
}))

vi.mock('@/api/listing', () => ({
  listTasks: vi.fn(),
  getComplianceReport: vi.fn(),
  getPushResults: vi.fn(),
  resumePush: vi.fn()
}))

const listTasksMock = vi.mocked(listTasks)
const getComplianceReportMock = vi.mocked(getComplianceReport)
const getPushResultsMock = vi.mocked(getPushResults)
const resumePushMock = vi.mocked(resumePush)

function makeTask(status: ListingTaskResponse['status']): ListingTaskResponse {
  return {
    task_id: 5,
    product_sku: 'SKU-5',
    target_platforms: ['amazon', 'ebay'],
    status
  }
}

const failedAmazon: ComplianceReportResponse = {
  platform: 'amazon',
  overall: 'fail',
  text_issues: [
    {
      severity: 'fail',
      rule: 'forbidden_word',
      field: 'title',
      message: '标题含违禁词',
      suggestion: '移除违禁词'
    }
  ],
  image_issues: [],
  forbidden_words: ['最便宜']
}

const passedEbay: ComplianceReportResponse = {
  platform: 'ebay',
  overall: 'pass',
  text_issues: [],
  image_issues: [],
  forbidden_words: []
}

let app: App | null = null
let container: HTMLElement | null = null

async function mountDetail(): Promise<HTMLElement> {
  container = document.createElement('div')
  document.body.appendChild(container)
  app = createApp({ render: () => h(TaskDetail) })
  app.use(ElementPlus)
  app.mount(container)
  await flushTasks()
  trackMount(app, container)
  return container
}

describe('刊登任务详情：合规结论与人工放行', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getPushResultsMock.mockResolvedValue({ data: { code: 200, message: 'ok', data: [] } } as never)
  })

  afterEach(() => {
    unmountAll()
    app = null
    container = null
    document.body.innerHTML = ''
  })

  it('reviewing 任务展示被阻断平台与原因，人工放行后按平台推送', async () => {
    listTasksMock.mockResolvedValue({
      data: { code: 200, message: 'ok', data: [makeTask('reviewing')] }
    } as never)
    getComplianceReportMock.mockResolvedValue({
      data: {
        code: 200,
        message: 'ok',
        data: { amazon: failedAmazon, ebay: passedEbay }
      }
    } as never)
    resumePushMock.mockResolvedValue({
      data: { code: 200, message: '推送完成', data: { task_id: 5, results: [], status: 'published' } }
    } as never)

    const el = await mountDetail()
    expect(el.textContent).toContain('被阻断平台')
    expect(el.textContent).toContain('amazon')

    findButton(el, '审核通过并推送')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushTasks()
    expect(document.body.textContent).toContain('未通过合规检查')

    findButton(document.body, '确认放行并推送')!.dispatchEvent(
      new MouseEvent('click', { bubbles: true })
    )
    await flushTasks()

    expect(resumePushMock).toHaveBeenCalledWith(5, { platforms: ['amazon'] })
  })

  it('非 reviewing 任务不提供人工放行动作', async () => {
    listTasksMock.mockResolvedValue({
      data: { code: 200, message: 'ok', data: [makeTask('published')] }
    } as never)
    getComplianceReportMock.mockResolvedValue({
      data: { code: 200, message: 'ok', data: { amazon: failedAmazon } }
    } as never)

    const el = await mountDetail()
    expect(findButton(el, '审核通过并推送')).toBeUndefined()
  })
})
