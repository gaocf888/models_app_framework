# 地降 NL2SQL QA 种子样例（nl2sql_qa_examples）
# RAG 摄入命名空间：nl2sql_qa_examples；供少样本示范，非单元测试黄金集。
# 周期口径：Δ=末−初；站点用层位0。业务包说明见上级「配置项说明.md」。

> 摄入命名空间：`nl2sql_qa_examples`  
> 方言：PostgreSQL · 表白名单 8 表  
> **周期口径**：`Δ = total_settle(窗末) − total_settle(窗初)`；**Δ<0 沉降、Δ>0 回弹**；站点沉降用监测层位=0 的 `station_name`  
> 灌库时 metadata 须带 `analysis_type`、`plan_item_id`、`plan_template_version=v1`

---

## subsidence_daily · q1 · 当日站点沉降快照

**问句（示例）**：查询昨日各监测站点分层标 total_settle，含行政区。

> 站点粒度应优先层位 0 代表标；若取快照可先按 `project_name` 再限定代表 `station_name`（见 `nl2sql_biz_knowledge_fcb_layer0_stations.md`）。

**SQL（骨架，时间窗由 NL2SQL 改写注入）**：

```sql
SELECT f.project_name, f.station_name, s.area, f.data_time, f.total_settle
FROM t_data_wash_fcb AS f
JOIN t_station AS s ON f.project_name = s.name
WHERE f.data_time >= @t_start AND f.data_time < @t_end
ORDER BY f.project_name, f.data_time DESC
```

---

## subsidence_daily · q1b · 日历日最新（孔隙水压力，单 ORDER BY）

**问句**：请帮我查询 F40(大丰营) 11月28日最新的孔隙水压力监测数据。

> 「某日最新」= **该日窗内**每 `station_name` 取 `data_time` 最大一行；保留日历谓词。  
> `DISTINCT ON` 时 **只能一段** `ORDER BY station_name, data_time DESC`；禁止再追加 `ORDER BY ABS(...)`。

```sql
SELECT DISTINCT ON (k.station_name)
  k.station_name AS device_name, k.project_name, s.area, k.pressure, k.data_time
FROM t_data_wash_kxsylj AS k
JOIN t_station AS s ON k.project_name = s.name
WHERE k.project_name = 'F40(大丰营)'
  AND k.data_time >= @t_start AND k.data_time < @t_end
ORDER BY k.station_name, k.data_time DESC
```

若需按 `|pressure|` 排序，外包：

```sql
SELECT * FROM (
  SELECT DISTINCT ON (k.station_name)
    k.station_name AS device_name, k.pressure, k.data_time
  FROM t_data_wash_kxsylj AS k
  WHERE k.project_name = 'F40(大丰营)'
    AND k.data_time >= @t_start AND k.data_time < @t_end
  ORDER BY k.station_name, k.data_time DESC
) snap
ORDER BY ABS(snap.pressure) DESC NULLS LAST
```

---

## subsidence_daily · q1c · 日起止区间时序

**问句**：查询 2026年11月1日到2026年11月5日 F40(大丰营) 孔隙水压力时序。

```sql
SELECT k.station_name, k.data_time, k.pressure
FROM t_data_wash_kxsylj AS k
WHERE k.project_name = 'F40(大丰营)'
  AND k.data_time >= @t_start AND k.data_time < @t_end
ORDER BY k.station_name, k.data_time
```

---

## subsidence_daily · q2 · 当日行政区汇总

**问句**：昨日按行政区汇总监测站点数与 total_settle 水平。

```sql
SELECT s.area, COUNT(DISTINCT f.project_name) AS station_cnt,
       AVG(f.total_settle) AS avg_total_settle,
       MAX(f.total_settle) AS max_total_settle,
       MIN(f.total_settle) AS min_total_settle
FROM t_data_wash_fcb AS f
JOIN t_station AS s ON f.project_name = s.name
WHERE f.data_time >= @t_start AND f.data_time < @t_end
GROUP BY s.area
ORDER BY s.area
```

---

## subsidence_weekly · q1 · 本周站点周期沉降（层位0 + 末−初）

**问句**：本周各站点 total_settle 周期沉降量（末值减初值，mm）。

> 站点维度：每个 `project_name` 仅用监测层位=0 的标（示例：`F8(周村)`→`F8-10`）。  
> `period_settle_mm = settle_end − settle_start`；**数值越负表示沉降越多**，排序用 `ORDER BY period_settle_mm ASC`。

```sql
WITH ranked AS (
  SELECT f.project_name, f.station_name, f.total_settle, f.data_time,
         ROW_NUMBER() OVER (PARTITION BY f.project_name, f.station_name ORDER BY f.data_time ASC) AS rn_asc,
         ROW_NUMBER() OVER (PARTITION BY f.project_name, f.station_name ORDER BY f.data_time DESC) AS rn_desc
  FROM t_data_wash_fcb AS f
  WHERE f.data_time >= @t_start AND f.data_time < @t_end
    AND f.station_name IN (
      'F8-10','F9-6','F10-7','F11-4','F1-7','F2-7','F27-8','F28-10','F7-7'
      /* 完整清单见 nl2sql_biz_knowledge_fcb_layer0_stations.md；生成时按范围裁剪 */
    )
)
SELECT project_name, station_name,
       MAX(CASE WHEN rn_asc = 1 THEN total_settle END) AS settle_start,
       MAX(CASE WHEN rn_desc = 1 THEN total_settle END) AS settle_end,
       MAX(CASE WHEN rn_desc = 1 THEN total_settle END) - MAX(CASE WHEN rn_asc = 1 THEN total_settle END) AS period_settle_mm
FROM ranked
GROUP BY project_name, station_name
ORDER BY period_settle_mm ASC
```

---

## subsidence_monthly · q1 · 本月分层标站点周期沉降

**问句**：本月朝阳区分层标站点周期沉降量。

```sql
WITH ranked AS (
  SELECT f.project_name, f.station_name, s.area, f.total_settle, f.data_time,
         ROW_NUMBER() OVER (PARTITION BY f.project_name, f.station_name ORDER BY f.data_time ASC) AS rn_asc,
         ROW_NUMBER() OVER (PARTITION BY f.project_name, f.station_name ORDER BY f.data_time DESC) AS rn_desc
  FROM t_data_wash_fcb AS f
  JOIN t_station AS s ON f.project_name = s.name
  WHERE f.data_time >= @t_start AND f.data_time < @t_end AND s.area = @district
    AND f.station_name IN ('F1-7','F2-7','F27-8','F28-10','F29-10')
)
SELECT project_name, station_name, area,
       MAX(CASE WHEN rn_desc = 1 THEN total_settle END) - MAX(CASE WHEN rn_asc = 1 THEN total_settle END) AS period_settle_mm
FROM ranked
GROUP BY project_name, station_name, area
ORDER BY period_settle_mm ASC
```

---

## subsidence_quarterly · q1 · 本季度主表沉降

**问句**：本季度通州区各站点季初季末 total_settle 差值（末减初）。

（SQL 结构同 weekly q1；行政区过滤 `s.area = '通州区'`；站点用层位 0 标。）

---

## nl2sql_direct · 单站层位0周期沉降

**问句**：F8(周村) 本季度站点沉降量。

```sql
WITH ranked AS (
  SELECT f.total_settle, f.data_time,
         ROW_NUMBER() OVER (ORDER BY f.data_time ASC) AS rn_asc,
         ROW_NUMBER() OVER (ORDER BY f.data_time DESC) AS rn_desc
  FROM t_data_wash_fcb AS f
  WHERE f.project_name = 'F8(周村)' AND f.station_name = 'F8-10'
    AND f.data_time >= @t_start AND f.data_time < @t_end
)
SELECT
  MAX(CASE WHEN rn_desc = 1 THEN total_settle END) - MAX(CASE WHEN rn_asc = 1 THEN total_settle END) AS period_settle_mm
FROM ranked
```

---

## nl2sql_direct · 压缩层 0-1 层间差（示意）

**问句**：F8(周村) 本季度浅部第一压缩层（层位0相对层位1）压缩量。

> `compress(0→1) = Δ(F8-10) − Δ(F8-7)`；边界标来自 `fcb_layer_map`。

```sql
-- 分别计算层位0(F8-10)与层位1(F8-7)的 Δ=末−初，再相减；可用两次子查询或条件聚合实现
```

---

## subsidence_quarterly · q2 · 地下水辅助

**问句**：本季度与分层标同 project_name 的地下水 deep/elevation 变化。

```sql
SELECT d.project_name, d.station_name, d.data_time, d.deep, d.elevation
FROM t_data_wash_dxswj AS d
WHERE d.data_time >= @t_start AND d.data_time < @t_end
  AND d.project_name IN (SELECT DISTINCT project_name FROM t_data_wash_fcb
                         WHERE data_time >= @t_start AND data_time < @t_end)
ORDER BY d.project_name, d.data_time
```

---

## subsidence_yearly · q4 · GNSS 年度位移

**问句**：本年度 GNSS 站点 displacement_3d 极值（勿用 fcb.total_settle）。

```sql
SELECT g.project_name,
       MIN(g.displacement_3d) AS min_disp3d,
       MAX(g.displacement_3d) AS max_disp3d
FROM t_data_wash_gnss AS g
WHERE g.data_time >= @t_start AND g.data_time < @t_end
GROUP BY g.project_name
ORDER BY max_disp3d DESC
```

---

## nl2sql_direct · 光纤站点时段明细

**问句**：请帮我查询尹家河上周的光纤监测数据。

```sql
SELECT g.project_name, g.data_time, g.total_settle, s.area
FROM t_data_wash_gq AS g
JOIN t_station AS s ON g.project_name = s.name
WHERE g.project_name = 'F22(尹家河)'
  AND g.data_time >= @t_start AND g.data_time < @t_end
ORDER BY g.data_time DESC
```

> 站点只用 `project_name`；禁止 `station_id` / `id` / `data_id` 过滤。时间窗由 NL2SQL 按「上周」意图注入。

---

## 自然语言直查（无 plan 槽位）

**问句**：朝阳区最近一周分层标沉降最大的 5 个站点。

> 「沉降最大」= 周期 `Δ=末−初` **最负**（沉降最多）；按 `project_name` 取层位 0 标后再排序 LIMIT 5。  
> 「最近一周」= **滚动**近 7 天（可用 `NOW() - INTERVAL '7 days'`），**不是**自然「本周」。

---

## nl2sql_direct · 朝阳区本周沉降最大站点（完整 Postgres 正例）

**问句**：请帮我查询北京市朝阳区本周最大沉降的站点是哪个。

> - **本周** = 自然周：`date_trunc('week', CURRENT_DATE)::date` ～ `+ INTERVAL '7 days'`（**禁止**写成 `CURRENT_DATE - INTERVAL '7 days'`）。  
> - 站点沉降用朝阳区层位 0 代表标：`F1-7,F2-7,F27-8,F28-10,F29-10`（见 `nl2sql_biz_knowledge_fcb_layer0_stations.md`）。  
> - `period_settle_mm = settle_end − settle_start`（末−初）；最大沉降 = `ORDER BY period_settle_mm ASC LIMIT 1`。  
> - 同一 `project_name + station_name` 取窗内最早/最晚各一条；缺初或缺末的站不参与。

```sql
WITH bounds AS (
  SELECT
    date_trunc('week', CURRENT_DATE)::date AS t_start,
    (date_trunc('week', CURRENT_DATE)::date + INTERVAL '7 days') AS t_end
),
ranked AS (
  SELECT
    f.project_name,
    f.station_name,
    s.area,
    f.total_settle,
    f.data_time,
    ROW_NUMBER() OVER (
      PARTITION BY f.project_name, f.station_name
      ORDER BY f.data_time ASC
    ) AS rn_asc,
    ROW_NUMBER() OVER (
      PARTITION BY f.project_name, f.station_name
      ORDER BY f.data_time DESC
    ) AS rn_desc
  FROM t_data_wash_fcb AS f
  JOIN t_station AS s ON f.project_name = s.name
  CROSS JOIN bounds AS b
  WHERE f.data_time >= b.t_start
    AND f.data_time < b.t_end
    AND s.area = '朝阳区'
    AND f.station_name IN ('F1-7', 'F2-7', 'F27-8', 'F28-10', 'F29-10')
),
period AS (
  SELECT
    project_name,
    station_name,
    area,
    MAX(CASE WHEN rn_asc = 1 THEN total_settle END) AS settle_start,
    MAX(CASE WHEN rn_desc = 1 THEN total_settle END) AS settle_end,
    MAX(CASE WHEN rn_desc = 1 THEN total_settle END) - MAX(CASE WHEN rn_asc = 1 THEN total_settle END) AS period_settle_mm
  FROM ranked
  GROUP BY project_name, station_name, area
  HAVING MAX(CASE WHEN rn_asc = 1 THEN total_settle END) IS NOT NULL
     AND MAX(CASE WHEN rn_desc = 1 THEN total_settle END) IS NOT NULL
)
SELECT
  project_name AS station_name,
  station_name AS layer0_mark,
  area,
  settle_start,
  settle_end,
  period_settle_mm
FROM period
ORDER BY period_settle_mm ASC
LIMIT 1;
```

## nl2sql_direct · 哪些行政区近期沉降相对偏大（区均周期Δ）

**问句**：哪些行政区近期沉降相对偏大？ / 哪些区近期沉降偏大？ / 各行政区近期沉降对比

> - **近期** = 滚动近 7 天（`NOW() - INTERVAL '7 days'` ～ `NOW()`；≠ 昨日快照，≠ 自然周「本周」）。  
> - 先对每个 `project_name` 用层位 0 代表标算 `period_settle_mm = 末 − 初`；再按 `s.area` 对站求 `AVG`。  
> - 「偏大」= 沉降更多 = `ORDER BY avg_period_settle_mm ASC`（越负越前）。  
> - **禁止** 站级去重列表冒充区汇总；**禁止**在含 `ROW_NUMBER` 的同一 SELECT 再 `GROUP BY`；**禁止**虚构 `settle_start_time`；**禁止** `project_name IN ('F1','F2')` 短码；**禁止**相关子查询逐站算初末；**禁止**对同站全部 `station_name` 做 AVG。

```sql
WITH bounds AS (
  SELECT
    (NOW() - INTERVAL '7 days') AS t_start,
    NOW() AS t_end
),
ranked AS (
  SELECT
    f.project_name,
    f.station_name,
    s.area,
    f.total_settle,
    f.data_time,
    ROW_NUMBER() OVER (
      PARTITION BY f.project_name, f.station_name
      ORDER BY f.data_time ASC
    ) AS rn_asc,
    ROW_NUMBER() OVER (
      PARTITION BY f.project_name, f.station_name
      ORDER BY f.data_time DESC
    ) AS rn_desc
  FROM t_data_wash_fcb AS f
  JOIN t_station AS s ON f.project_name = s.name
  CROSS JOIN bounds AS b
  WHERE f.data_time >= b.t_start
    AND f.data_time < b.t_end
    AND f.station_name IN (
      'F8-10','F9-6','F10-7','F11-4','F3-10','F5-7','F12-7','F13-10','F14-9','F15-10',
      'F16-10','F42-5','F6-7','F17-8','F18-10','F19-10','F20-10','F21-10','F22-10','F23-8',
      'F24-8','F25-7','F26-9','F1-7','F2-7','F27-8','F28-10','F29-10','F7-7','F30-9',
      'F31-9','F32-9','F33-9','F34-10','F35-10','F36-8','F4-10','F37-9','F38-10','F39-10',
      'F40-10','F41-10'
      /* 完整清单见 nl2sql_biz_knowledge_fcb_layer0_stations.md */
    )
),
period AS (
  SELECT
    project_name,
    station_name,
    area,
    MAX(CASE WHEN rn_desc = 1 THEN total_settle END) - MAX(CASE WHEN rn_asc = 1 THEN total_settle END) AS period_settle_mm
  FROM ranked
  GROUP BY project_name, station_name, area
  HAVING MAX(CASE WHEN rn_asc = 1 THEN total_settle END) IS NOT NULL
     AND MAX(CASE WHEN rn_desc = 1 THEN total_settle END) IS NOT NULL
)
SELECT
  area,
  COUNT(DISTINCT project_name) AS station_cnt,
  AVG(period_settle_mm) AS avg_period_settle_mm
FROM period
GROUP BY area
ORDER BY avg_period_settle_mm ASC;
```

---

## 运维中间库示例（om_result）

> 聊天口径：一律最新 `snapshot_time`；离线列表必须 `status = 0`。自动报告另绑窗末日批次，勿按报告窗改写本页示例。

Q: 各仪器类型当前在线率是多少？
A: 查 om_result.t_om_device_online_by_type，WHERE snapshot_time = (SELECT max(snapshot_time) FROM om_result.t_om_device_online_by_type)，SELECT type, online_rate, online, offline, total。

Q: 当前有哪些告警仪器？
A: 查 om_result.t_om_device_alarm_list，WHERE snapshot_time = (SELECT max(snapshot_time) FROM om_result.t_om_device_alarm_list)；可选算 now()-off_time 为持续时长。勿为取 max 再引用 t_om_data_alarm_summary。

Q: 当前告警设备占比是多少？
A: 查 om_result.t_om_data_alarm_summary（对本表滤最新 snapshot_time），SELECT total_count, alarm_count, ROUND(alarm_count::numeric / NULLIF(total_count, 0) * 100, 2) AS alarm_ratio_pct。勿用 week_avg/month_avg 冒充当前占比。

Q: 现在有哪些离线设备？各自离线多久了？
A: 查 om_result.t_om_offline_device_list，WHERE status = 0 AND snapshot_time = (SELECT max(snapshot_time) FROM om_result.t_om_offline_device_list)；SELECT type, name, area_name, data_collect_time, now()::timestamp - data_collect_time::timestamp AS offline_duration, FLOOR(EXTRACT(EPOCH FROM (now()::timestamp - data_collect_time::timestamp))/86400)::int AS offline_days。

Q: GNSS 离线设备有几台、离线天数分别多少？
A: 同上离线表，加 type = 'GNSS'（或库内等价 type）且 status = 0 + 最新批次；COUNT(*) 与按 name 的 offline_days。

Q: 朝阳区分层标沉降了多少？
A: 沉降问句，查 t_data_wash_fcb JOIN t_station，勿查 t_om_*。
