import { beforeEach, describe, expect, it, vi } from 'vitest'
import request from '@/api/index'
import { uploadProductImage } from '@/api/products'

vi.mock('@/api/index', () => ({
  default: {
    post: vi.fn()
  }
}))

const postMock = vi.mocked(request.post)

describe('uploadProductImage 商品原图上传', () => {
  beforeEach(() => {
    postMock.mockReset()
  })

  it('以 multipart 提交到商品图片端点并解包 data', async () => {
    const data = { url: 'http://cdn/a.png', asset_id: 1, size: 3, content_type: 'image/png' }
    postMock.mockResolvedValueOnce({ data: { code: 200, message: 'ok', data } } as never)
    const file = new File(['abc'], 'a.png', { type: 'image/png' })

    await expect(uploadProductImage('prod_1', file)).resolves.toEqual(data)

    expect(postMock).toHaveBeenCalledTimes(1)
    const [url, body] = postMock.mock.calls[0]
    expect(url).toBe('/products/prod_1/images')
    expect(body).toBeInstanceOf(FormData)
    expect((body as FormData).get('file')).toBe(file)
  })
})
