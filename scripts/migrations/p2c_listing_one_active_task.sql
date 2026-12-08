-- 一键刊登任务级幂等：同一租户同一商品至多一个未终态刊登任务。
-- 幂等迁移：可重复执行。
--
-- 前置检查（若有输出则先人工清理重复未终态任务，否则建索引会失败）：
--   SELECT tenant_id, product_sku, COUNT(*)
--   FROM listing_tasks
--   WHERE status NOT IN ('completed', 'published', 'partial', 'failed')
--   GROUP BY tenant_id, product_sku
--   HAVING COUNT(*) > 1;

CREATE UNIQUE INDEX IF NOT EXISTS uq_listing_tasks_active_per_product
ON listing_tasks (tenant_id, product_sku)
WHERE status NOT IN ('completed', 'published', 'partial', 'failed');
