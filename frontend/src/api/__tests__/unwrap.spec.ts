import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AxiosResponse } from 'axios'
import request from '@/api/index'
import type { ApiResponse, PageResponse } from '@/types/api'
import type { Product } from '@/types/product'
import type { TaskDetail, TaskStatusResponse } from '@/types/task'
import type { AssetItem } from '@/types/assets'
import {
  createProduct,
  deleteProduct,
  getProductById,
  getProducts,
  updateProduct
} from '@/api/products'
import {
  cancelTask,
  createTask,
  deleteTask,
  getTaskById,
  getTaskStatus,
  getTasks
} from '@/api/tasks'
import { deleteAsset, getAsset, listAssets } from '@/api/assets'

vi.mock('@/api/index', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn()
  }
}))

const mockedRequest = request as unknown as {
  get: ReturnType<typeof vi.fn>
  post: ReturnType<typeof vi.fn>
  put: ReturnType<typeof vi.fn>
  delete: ReturnType<typeof vi.fn>
}

function wrapped<T>(data: T): AxiosResponse<ApiResponse<T>> {
  return {
    data: { code: 200, message: 'ok', data },
    status: 200,
    statusText: 'OK',
    headers: {},
    config: {} as never
  } as AxiosResponse<ApiResponse<T>>
}

const product = { product_id: 'prod_1', name: '测试商品' } as Product
const productPage = {
  items: [product],
  total: 1,
  page: 1,
  page_size: 10,
  pages: 1
} as PageResponse<Product>
const taskStatus = { task_id: 'task_1', status: 'running', progress: 40 } as TaskStatusResponse
const taskDetail = { task_id: 'task_1', status: 'running' } as TaskDetail
const asset = { asset_id: 1, url: '/a.png' } as AssetItem

beforeEach(() => {
  vi.clearAllMocks()
})

describe('主链路 API 返回值', () => {
  it('商品 API 直接返回业务数据', async () => {
    mockedRequest.get.mockResolvedValue(wrapped(productPage))
    mockedRequest.get.mockResolvedValueOnce(wrapped(productPage))
    mockedRequest.get.mockResolvedValueOnce(wrapped(product))
    mockedRequest.post.mockResolvedValueOnce(wrapped(product))
    mockedRequest.put.mockResolvedValueOnce(wrapped(product))
    mockedRequest.delete.mockResolvedValueOnce(wrapped(null))

    await expect(getProducts({ page: 1, page_size: 10 })).resolves.toEqual(productPage)
    await expect(getProductById('prod_1')).resolves.toEqual(product)
    await expect(createProduct({ name: '测试商品', category: 'digital' } as never)).resolves.toEqual(product)
    await expect(updateProduct('prod_1', { name: '新名称' })).resolves.toEqual(product)
    await expect(deleteProduct('prod_1')).resolves.toBeNull()
  })

  it('任务 API 直接返回业务数据', async () => {
    mockedRequest.get.mockResolvedValueOnce(wrapped(productPage))
    mockedRequest.get.mockResolvedValueOnce(wrapped(taskDetail))
    mockedRequest.get.mockResolvedValueOnce(wrapped(taskStatus))
    mockedRequest.post.mockResolvedValueOnce(wrapped({ task_id: 'task_1' }))
    mockedRequest.post.mockResolvedValueOnce(wrapped({ task_id: 'task_1', cancelled: true }))
    mockedRequest.delete.mockResolvedValueOnce(wrapped(null))

    await expect(getTasks({ page: 1, page_size: 10 })).resolves.toEqual(productPage)
    await expect(getTaskById('task_1')).resolves.toEqual(taskDetail)
    await expect(getTaskStatus('task_1')).resolves.toEqual(taskStatus)
    await expect(createTask({ product_id: 'prod_1' } as never)).resolves.toEqual({ task_id: 'task_1' })
    await expect(cancelTask('task_1')).resolves.toEqual({ task_id: 'task_1', cancelled: true })
    await expect(deleteTask('task_1')).resolves.toBeNull()
  })

  it('资产 API 直接返回业务数据', async () => {
    mockedRequest.get.mockResolvedValueOnce(wrapped([asset]))
    mockedRequest.get.mockResolvedValueOnce(wrapped(asset))
    mockedRequest.delete.mockResolvedValueOnce(wrapped(null))

    await expect(listAssets({ task_id: 'task_1' })).resolves.toEqual([asset])
    await expect(getAsset(1)).resolves.toEqual(asset)
    await expect(deleteAsset(1)).resolves.toBeNull()
  })
})
