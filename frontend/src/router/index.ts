import { createRouter, createWebHistory } from 'vue-router'
import type { RouteRecordRaw } from 'vue-router'

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    component: () => import('@/components/Layout/index.vue'),
    redirect: '/dashboard',
    children: [
      {
        path: 'dashboard',
        name: 'Dashboard',
        component: () => import('@/views/Dashboard.vue'),
        meta: {
          title: '仪表盘',
          icon: 'Odometer'
        }
      },
      {
        path: 'products',
        name: 'Products',
        component: () => import('@/views/products/index.vue'),
        meta: {
          title: '商品管理',
          icon: 'Goods'
        }
      },
      {
        path: 'products/create',
        name: 'ProductCreate',
        component: () => import('@/views/products/Create.vue'),
        meta: {
          title: '创建商品',
          hidden: true
        }
      },
      {
        path: 'products/:id/edit',
        name: 'ProductEdit',
        component: () => import('@/views/products/Edit.vue'),
        meta: {
          title: '编辑商品',
          hidden: true
        }
      },
      {
        path: 'tasks',
        name: 'Tasks',
        component: () => import('@/views/tasks/index.vue'),
        meta: {
          title: '任务管理',
          icon: 'List'
        }
      },
      {
        path: 'tasks/create',
        name: 'TaskCreate',
        component: () => import('@/views/tasks/Create.vue'),
        meta: {
          title: '创建任务',
          hidden: true
        }
      },
      {
        path: 'tasks/:id',
        name: 'TaskDetail',
        component: () => import('@/views/tasks/Workbench.vue'),
        meta: {
          title: '任务详情',
          hidden: true
        }
      },
      {
        path: 'assets',
        name: 'Assets',
        component: () => import('@/views/assets/index.vue'),
        meta: {
          title: '资产库',
          icon: 'Files'
        }
      },
      {
        path: 'knowledge',
        name: 'Knowledge',
        component: () => import('@/views/knowledge/index.vue'),
        meta: {
          title: '知识库管理',
          icon: 'Collection'
        }
      },
      {
        path: 'knowledge/search',
        name: 'KnowledgeSearch',
        component: () => import('@/views/knowledge/Search.vue'),
        meta: {
          title: '检索测试',
          hidden: true
        }
      },
      {
        path: 'memory-proposals',
        name: 'MemoryProposals',
        component: () => import('@/views/memory/Proposals.vue'),
        meta: {
          title: '记忆审核',
          icon: 'Memo'
        }
      },
      // 刊登工具
      {
        path: 'listing/import',
        name: 'ListingProductImport',
        component: () => import('@/views/listing/ProductImport.vue'),
        meta: {
          title: '商品导入',
          icon: 'Upload'
        }
      },
      {
        path: 'listing/tasks',
        name: 'ListingTaskList',
        component: () => import('@/views/listing/TaskList.vue'),
        meta: {
          title: '刊登任务',
          icon: 'Promotion'
        }
      },
      {
        path: 'listing/tasks/:id',
        name: 'ListingTaskDetail',
        component: () => import('@/views/listing/TaskDetail.vue'),
        meta: {
          title: '任务详情',
          hidden: true
        }
      },
      {
        path: 'listing/configs',
        name: 'ListingAdapterConfig',
        component: () => import('@/views/listing/AdapterConfig.vue'),
        meta: {
          title: '适配器配置',
          icon: 'Setting'
        }
      },
      // AI 会话记录
      {
        path: 'conversation',
        name: 'Conversation',
        component: () => import('@/views/conversation/index.vue'),
        meta: {
          title: 'AI 会话记录',
          icon: 'ChatDotRound'
        }
      },

      // 模型厂商管理
      {
        path: 'providers',
        name: 'ModelProviders',
        component: () => import('@/views/providers/index.vue'),
        meta: {
          title: '模型厂商',
          icon: 'Cpu'
        }
      }
    ]
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

// 路由守卫 - 设置页面标题
router.beforeEach((to, _from, next) => {
  const title = to.meta.title as string
  if (title) {
    document.title = `${title} - Agent Part`
  }
  next()
})

export default router