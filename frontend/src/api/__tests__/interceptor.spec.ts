import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError } from 'axios'
import { ElMessage } from 'element-plus'
import request from '@/api/index'

vi.mock('element-plus', () => ({
  ElMessage: {
    error: vi.fn()
  }
}))

const messageError = vi.mocked(ElMessage.error)

describe('axios 错误契约', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.stubGlobal('localStorage', {
      getItem: vi.fn(),
      removeItem: vi.fn()
    })
    vi.stubGlobal('window', {
      location: { href: 'http://localhost/dashboard' }
    })
  })

  it('401 只做一次全局提示，并跳转首页', async () => {
    const requestError = new AxiosError('Unauthorized', 'ERR_BAD_REQUEST', {} as never, null, {
      status: 401
    } as never)

    await expect(
      request.get('/tasks', {
        adapter: () => Promise.reject(requestError)
      })
    ).rejects.toThrow('Unauthorized')

    expect(messageError).toHaveBeenCalledExactlyOnceWith('未授权，请重新登录')
    expect(localStorage.removeItem).toHaveBeenCalledWith('token')
    expect(window.location.href).toBe('/')
  })

  it('业务失败只做一次全局提示', async () => {
    await expect(
      request.post('/tasks', {}, {
        adapter: () => Promise.resolve({
          data: { code: 500, message: '业务失败', data: null },
          status: 200,
          statusText: 'OK',
          headers: {},
          config: { headers: {} } as never
        })
      })
    ).rejects.toThrow('业务失败')

    expect(messageError).toHaveBeenCalledExactlyOnceWith('业务失败')
  })
})
