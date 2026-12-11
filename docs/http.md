# HTTP 字段

启动前设置 CATALOG_VIEWER_TOKEN、CATALOG_EDITOR_TOKEN 和 CATALOG_PUBLISHER_TOKEN，三个值须各不相同且至少 24 字符。
通过 Authorization: Bearer … 传递凭据。服务监听回环地址时，可直接从同机调用。各角色可用 CATALOG_<ROLE>_ACTOR 绑定稳定业务账号。

| 方法 | 路径 | 输入或作用 |
|---|---|---|
| GET | /healthz | 运行时版本、SQLite 日志模式和当前发布 |
| GET | /v1/profile | 项目场景、查询样例和操作名称 |
| POST | /v1/search | query 对象和可选 observe 布尔值，记录曝光后返回 impression_id |
| POST | /v1/restorations | 汛痕复原 query：purpose=汛痕复原、reach、minute，返回原报峰值、有据站数、展线高度与落笔理由 |
| POST | /v1/feedback | impression_id、item_id、event |
| GET | /v1/deltas | after、ceiling、limit，游标页只含变更元数据 |
| GET | /v1/releases | 版本、策略摘要和草稿状态 |
| POST | /v1/preview | revision、可选 examples 数组 |
| POST | /v1/ingest | 一个或多个具备 id 和单调 sequence 的 events |
| POST | /v1/stage | policy 对象 |
| POST | /v1/publish | revision、expected_generation、可选校验字段 |
| POST | /v1/rollback | expected_generation、target_generation |
| POST | /v1/operate | command、payload、expected_generation |
| GET | /v1/audit | after |
| GET | /v1/measurements | generation |

变更请求需指定 Idempotency-Key。同账号使用相同键重放内容会读回原结果。换内容须换键。
输入错误、未授权、版本冲突分别返回 400、401/403、409。错误响应带 error 和 message。

## 汛痕复原（历史 as-of 口径）

`/v1/restorations` 与日常水情检索口径不同。复原只认**观测于选定分钟、已公开且至今仍有效（未撤回）**的原报：

- `reported_peak_mm`（原报峰值）：符合条件原报的最高毫米读数，含尚未核清的存疑孤证。
- `evidenced_stations`（有据站数）：拥有这类原报的不同测站数，每站只计一次。
- `line_height_mm`（展线高度）：只取**已核清**原报的最高读数；带「浪尖待核」批注或 `verified=false` 的孤证不刻进展墙，仅在 `doubtful_peak_mm` 注明存疑。
- `line_reason`（落笔理由）：说明展线取舍。无核清依据时高度为 `null`，不落笔。

换表只更换现役设备，不改变当年底稿，因此复原不按当前设备代次过滤；日常 `/v1/search` 仍只发当时在用设备的有效公告。
整份复原结果固定在同一个发布代次快照上：撤回生效前后并发查询，每次只能拿到撤回前或撤回后的完整一份，不会混合。撤回以墓碑（`withdrawn=true`、更高 sequence）生效，晚到的旧记录与换表单重试都不会把它带回。
