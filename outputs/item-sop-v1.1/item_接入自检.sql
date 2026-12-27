-- item 数据接入 SOP 业务对接方版 V1.1 | MaxCompute | 只读模板
-- 在 item_aix 空间对待验批次逐条执行 Q1 至 Q5。每条仅返回异常，全部为 0 行后才能提交。
-- 运行前请替换以下示例参数，不执行建表、删表或分区写入。
-- 1. 明细 dwd_hr_item_aix_detail_df 和待验指标 aix_metric_batch 均限于本次供数范围。
--    aix_metric_batch 为占位名，换成平台回执指定的本批候选表或等价视图，沿用指标表字段及 ds。
--    若只有共享表，先由获授权的发布方按本批供数范围取数。不能只靠员工当前部门推断来源。
-- 2. 数据分区示例为 20261222。三张字典 ds 分别改为本次使用的有效版本，未必等于数据分区。
--    AIX 是 type_scope，aix 是 dept_code。列名、状态枚举及部门范围请与回执核对。
-- 3. Q1 至 Q4 检查本部门整批结果，Q5 按来源集合、周期和指标逐项执行。
--    Q5 默认一个员工一条有效获奖事件计 1 次，已去重，未获奖者无行。仅适用于此口径。
-- 4. 提交前人工核实源表与湖表行数、人数及非空预期，复核人员唯一匹配、扩展键和格式。
--    请勿将以下对账模板当作已在生产环境验证的加工任务。

-- Q1  明细及指标主键非空且唯一。另查指标业务粒度，防止换了 id 仍重复汇总。
WITH d AS (
    SELECT id FROM dwd_hr_item_aix_detail_df WHERE ds = '20261222'
), m AS (
    SELECT id, eid, period_type, period_name, metric_code
    FROM aix_metric_batch WHERE ds = '20261222'
)
SELECT 'DETAIL_ID' AS issue, id AS bad_key, COUNT(1) AS row_cnt
FROM d
GROUP BY id
HAVING COALESCE(TRIM(id), '') = '' OR COUNT(1) > 1
UNION ALL
SELECT 'METRIC_ID', id, COUNT(1)
FROM m
GROUP BY id
HAVING COALESCE(TRIM(id), '') = '' OR COUNT(1) > 1
UNION ALL
SELECT 'METRIC_GRAIN', CONCAT(COALESCE(eid,''), '/', COALESCE(period_type,''),
       '/', COALESCE(period_name,''), '/', COALESCE(metric_code,'')), COUNT(1)
FROM m
GROUP BY eid, period_type, period_name, metric_code
HAVING COUNT(1) > 1 OR COALESCE(TRIM(period_type),'') = ''
    OR COALESCE(TRIM(period_name),'') = '' OR COALESCE(TRIM(metric_code),'') = '';

-- Q2  采集时 EID 和工号至少一项。以下在人员映射后执行，统计与主键均使用 EID。
WITH people AS (
    SELECT 'DETAIL' AS src, id, eid, emp_badge
    FROM dwd_hr_item_aix_detail_df WHERE ds = '20261222'
    UNION ALL
    SELECT 'METRIC' AS src, id, eid, emp_badge
    FROM aix_metric_batch WHERE ds = '20261222'
)
SELECT src, id,
       CASE WHEN COALESCE(TRIM(emp_badge),'') = '' THEN 'MISSING_BOTH'
            ELSE 'EID_NOT_RESOLVED' END AS issue
FROM people
WHERE COALESCE(TRIM(eid),'') = '';

-- Q3  事件日期为真实公历日期 yyyy-MM-dd。用字符串校验避免异常日期转换中断查询。
-- 闰年为能被 4 整除的非世纪年，或能被 400 整除的世纪年。
SELECT id, data_date
FROM dwd_hr_item_aix_detail_df
WHERE ds = '20261222'
  AND (data_date IS NULL OR LENGTH(data_date) <> 10
       OR NOT (data_date RLIKE '^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$')
       OR SUBSTR(data_date,1,4) = '0000'
       OR (SUBSTR(data_date,6,2) IN ('04','06','09','11') AND SUBSTR(data_date,9,2) = '31')
       OR (SUBSTR(data_date,6,2) = '02' AND SUBSTR(data_date,9,2) > '29')
       OR (SUBSTR(data_date,6,5) = '02-29'
           AND NOT (SUBSTR(data_date,1,4) RLIKE '^([0-9]{2}(0[48]|[2468][048]|[13579][26])|(0[48]|[2468][048]|[13579][26])00)$')));

-- Q4  类型、大类、来源和指标须在相应的有效字典中。建议类另核对状态。
WITH d AS (
    SELECT id, type_code, event_category, source_code, event_status
    FROM dwd_hr_item_aix_detail_df WHERE ds = '20261222'
), m AS (
    SELECT id, metric_code FROM aix_metric_batch WHERE ds = '20261222'
), types_ok AS (
    SELECT DISTINCT type_code, event_category FROM dim_hr_item_data_type_df
    WHERE ds = '20261222' AND type_scope = 'AIX' AND status = 1
), sources_ok AS (
    SELECT DISTINCT source_code FROM dim_hr_item_data_source_df
    WHERE ds = '20261222' AND dept_code = 'aix' AND status = 1
), metrics_ok AS (
    SELECT DISTINCT metric_code FROM dim_hr_item_metric_dict_df
    WHERE ds = '20261222' AND status = 1
)
SELECT d.id, 'TYPE_OR_CATEGORY' AS issue FROM d
LEFT JOIN types_ok t ON d.type_code = t.type_code AND d.event_category = t.event_category
WHERE t.type_code IS NULL OR COALESCE(TRIM(d.event_category),'') = ''
UNION ALL
SELECT d.id, 'SOURCE_CODE' FROM d
LEFT JOIN sources_ok s ON d.source_code = s.source_code
WHERE s.source_code IS NULL
UNION ALL
SELECT m.id, 'METRIC_CODE' FROM m
LEFT JOIN metrics_ok k ON m.metric_code = k.metric_code
WHERE k.metric_code IS NULL
UNION ALL
SELECT d.id, 'SUGGESTION_STATUS' FROM d
WHERE d.event_category = 'SUGGESTION'
  AND COALESCE(d.event_status,'') NOT IN ('PROPOSED','ADOPTED','IMPLEMENTED','REJECTED');

-- Q5  单部门 2026 自然年 HONOR_CNT 双向对账。只比较同一批次、同一周期、同一来源范围。
-- 先核对明细有效性，跨源时须在 expected_rows 前统一加上授权范围内所有来源并按业务键去重。
-- 若要求补零，用应覆盖人员清单作为基础生成预期行。双方都空时请另核实是否漏传。
-- 非计数指标需同时调整明细筛选、expected_value 和比较列。例如状态比文本列，
-- 完成率以同口径分子分母重算并按约定精度比较。detail_count 仍为实际参与的记录条数。
WITH expected_rows AS (
    SELECT eid, COUNT(1) AS expected_count, COUNT(1) AS expected_value
    FROM dwd_hr_item_aix_detail_df
    WHERE ds = '20261222' AND event_category = 'HONOR'
      AND data_date >= '2026-01-01' AND data_date < '2027-01-01'
    GROUP BY eid
), actual_rows AS (
    SELECT id, eid, detail_count, metric_value
    FROM aix_metric_batch
    WHERE ds = '20261222' AND period_type = 'YEAR' AND period_name = '2026'
      AND metric_code = 'HONOR_CNT'
)
SELECT COALESCE(e.eid, a.eid) AS eid, a.id, e.expected_count, a.detail_count,
       e.expected_value, a.metric_value,
       CASE WHEN e.eid IS NULL THEN 'EXTRA_METRIC'
            WHEN a.eid IS NULL THEN 'MISSING_METRIC'
            WHEN a.detail_count IS NULL OR a.detail_count <> e.expected_count THEN 'DETAIL_COUNT'
            ELSE 'METRIC_VALUE' END AS issue
FROM expected_rows e FULL OUTER JOIN actual_rows a ON e.eid = a.eid
WHERE e.eid IS NULL OR a.eid IS NULL
   OR a.detail_count IS NULL OR a.detail_count <> e.expected_count
   OR a.metric_value IS NULL OR a.metric_value <> e.expected_value;
