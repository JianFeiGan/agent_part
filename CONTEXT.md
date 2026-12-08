# CONTEXT

本文件是术语表，只解释「我们说的词是什么意思」。不含实现细节、不含代码约定。

## 生成任务（Generation Task）

用户提交一个商品 + 一组生成要求后，系统跑的一条工作流。产出图片和/或视频。

**状态机**（`TaskStatus`，五态）：
| 状态 | 含义 |
|---|---|
| `pending` | 已创建，未开始执行 |
| `running` | 工作流执行中 |
| `completed` | 成功完成 |
| `failed` | 失败。进度值保留，不清零 |
| `cancelled` | 被用户取消。进度值保留 |

失败与取消**不清零进度**，避免前端进度条回跳。

## 刊登任务（Listing Task）

把已生成的资产按平台组装成素材包，推送到第三方电商平台（Amazon / eBay / Shopify）的一条工作流。

**状态机**（`TaskStatus`，八态）：
`pending` → `generating` → `reviewing` → `pushing` → `completed` / `published` / `partial` / `failed`

其中 `partial` 表示「部分平台推送成功」，是刊登特有的终态。

## 合规阻断（Compliance Block）

合规检查判定 FAIL、因此不允许自动推送的平台。任务在存在合规阻断时停在 `reviewing`，直到人工审核放行。
_Avoid_: 失败平台、拦截

## 人工放行（Human Approval）

人对被合规阻断的平台做出的显式「允许推送」决定。放行是接口上的显式动作，不是隐含在「调用了哪个端点」里。
_Avoid_: 强制推送、跳过合规

## ⚠️ 同名词：两个 TaskStatus

「生成任务」与「刊登任务」的状态类型**在代码里都叫 `TaskStatus`**，但它们是**两套不同的状态机**，不可互换：

- 生成任务：`frontend/src/types/task.ts` 的 `TaskStatus` **枚举**
- 刊登任务：`frontend/src/types/listing.ts` 的 `TaskStatus` **联合类型**

两者**共享 `pending`、`completed`、`failed` 三个状态名**，但刊登还独有 `generating`、`reviewing`、`pushing`、`published`、`partial`。

后果：把生成任务的状态映射函数用在刊登任务上，`published` 和 `partial` 会被静默误判为兜底样式（不报错，只是显示错）。**改状态相关代码前先确认是哪一套。**

## 商品视觉生成主链路（Generation Main Flow）

从商品信息出发，创建生成任务，观察任务执行状态与 Agent 进度，最终查看/使用产出的图片或视频的用户流程。

## 任务工作台（Task Workbench）

单个生成任务的执行观测页面。默认展示任务概览与结果；Agent 执行明细作为二级信息查看。

## 商品（Product）

被生成资产的主体，含类目、品牌、卖点、规格。

## 商品原图（Source Image）

用户上传的原始商品图片，作为视觉生成的参考输入。它是输入，不是资产。
_Avoid_: 素材图、资产

## 一键刊登（One-Click Listing）

从已完成的生成任务直接创建刊登任务的动作。目标平台由用户当场选择，不取默认值；同一生成任务同时只允许存在一个未终态的刊登任务。
_Avoid_: 自动刊登、快速刊登

## 资产（Asset）

工作流产出的、已落库并有存储地址的文件：图片或视频。用「资产」指代产出文件本身。
_Avoid_: 素材、产物

## 素材包（Asset Package）

推送到某个平台时，按该平台要求组装的资产引用集合（主图、变体图、视频等）。素材包是推送时的视图，不落库；同一个资产可以出现在多个素材包里。
_Avoid_: 资产、素材

## Agent

工作流中的一个执行节点。七个 Agent 按序协作：编排调度 → 需求分析 → 创意策划 → 视觉设计 → 图片生成 / 视频生成 → 质量审核。

## 知识库（Knowledge Base）

供 RAG 检索的企业文档集合，分四类：品牌规范、类目知识、成功案例、合规规则。
