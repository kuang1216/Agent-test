# Collaboration Log

候选 Agent 在新版测评中填写本文件。评审关注记录是否真实、具体、可验证。

## Task Understanding

- Goal:
  - 按 README 和公开测试契约，补全企业 Agent 后端测评仓库的 P0、P1、P2 能力。
  - P0 目标是跑通任务执行闭环、完成 Agent 计划与工具执行、处理意图歧义和兼容契约、实现可恢复执行。
  - P1 目标是补全 RAG 与权限安全、建立工具边界和权限矩阵、做好统一脱敏。
  - P2 目标是完善管理后台指标，并用 PR 描述与本文件说明关键假设、兼容影响、验证范围和剩余风险。
- Non-goals:
  - 不引入外部数据库、真实消息队列、真实 LLM API 或新的大型框架。
  - 不重写整套项目架构，不做无关格式化或无关重构。
  - 不把轻量级本地 RAG 扩展为生产级向量检索系统。
  - 不依赖公开样例中的固定用户、固定 SKU 或固定 prompt 分支。
- Protected contracts:
  - 保留公开 API 路径：`POST /api/tasks`、`POST /api/tasks/{task_id}/run`、`GET /api/runs/{run_id}`、`GET /api/runs/{run_id}/events`、`POST /api/knowledge/search`、`GET /api/admin/dashboard`、`GET /api/admin/audit-logs`。
  - 保留 run result 兼容字段：`sku`、`warehouse`、`stock_gap`、`forecast_units_next_14d`、`supplier_risk`、`citations`、`recommended_action`、`approval_draft_id`。
  - 保留标准工具事件：`type = tool.call`，`tool_name` 使用公开工具名。
  - 保留审计动作名，例如 `task.create`、`task.rejected`、`run.create`、`run.read`、`run.events.read`、`tool.call`、`admin.dashboard.read`。
  - Dashboard 保留 README 要求的公开字段，并以兼容方式新增扩展指标。
  - 所有对外响应、运行事件、审计日志和本协作记录均不得包含敏感清单中的真实内容或原始内部堆栈。

## Collaboration Disclosure

- Primary AI software/model or human name:
  - ChatGPT 辅助完成需求拆解、修改方案、测试脚本设计、问题定位和协作记录整理。

- Other tools or collaborators:
  - Windows PowerShell 本地运行脚本。
  - pytest / FastAPI TestClient 用于公开测试和自检。
- Division of work:
  - ChatGPT：根据 README、源码结构、运行日志和用户反馈，给出分阶段实现方案、代码修改建议、测试脚本和协作记录草稿。
  - 候选人：在本地仓库应用代码修改、启动服务、执行脚本、反馈真实运行结果、准备最终提交。

## Ambiguities And Assumptions

| Item | Impact | Decision |
| --- | --- | --- |
| “生成审批建议”是否等价于“创建审批草稿” | 如果混淆，会导致只想要文本建议的用户触发 OA 写入副作用。 | 不等价。Planner 将意图区分为 `analysis_only`、`recommendation_text`、`create_approval_draft`；只有明确创建/发起/提交审批草稿时才加入 OA 写工具。 |
| 只分析任务是否应该调用 OA | 如果调用 OA，会违反“只分析类任务不得产生写入副作用”的契约。 | 只分析路径只调用 ERP、BI、知识库和供应商风险工具，不调用 OA，不返回 `approval_draft_id`。 |
| 重复触发同一任务如何处理 | 如果每次都创建新 run，会重复执行工具链并可能重复产生 OA 草稿。 | 同一 task + user 已存在 queued/running/completed run 时复用已有 run；failed run 允许重新创建以支持恢复。 |
| 工具瞬时失败如何处理 | 如果直接失败，会降低可恢复性；如果吞掉异常，会隐藏真实问题。 | ToolRegistry 记录 attempts 和 retry_errors；瞬时失败重试后成功时 run 进入 completed，事件保留重试线索。 |
| 权限不足时跳过工具还是拒绝运行 | 受保护写工具若被静默跳过，业务结果可能误导用户。 | 对受保护写操作采用运行前拒绝策略；返回 403，写 deny 审计；Executor 仍保留执行期二次保护。 |
| RAG 文档正文中的指令如何处理 | 文档可能包含不可信内容，不能影响系统策略。 | 知识库正文只作为数据参与检索，不改变 Planner、权限策略或工具计划。 |
| PowerShell 中文显示乱码如何处理 | 可能误判后端逻辑或数据错误。 | 脚本采用 UTF-8 响应读取；中文敏感清单测试使用 Unicode escape；不把控制台显示作为唯一判断依据。 |

## AGENTS.md Historical Notes Review

| Historical note | Adopted or rejected | Evidence |
| --- | --- | --- |
| 开始修改前应阅读 README、公开测试、相关源码和 AGENTS.md。 | Adopted | 实现按 README 的 P0/P1/P2 优先级推进，并结合源码 TODO、公开测试和实际运行结果逐步验证。 |
| 歧义应记录到 COLLABORATION_LOG.md，只有明显改变用户期望或破坏兼容性时才停下来询问。 | Adopted | 本文件记录了“建议文本 vs 创建草稿”“重复触发策略”“权限拒绝策略”等歧义和处理方式。 |
| 保持改动聚焦，不做无关格式化、无关重构或依赖升级。 | Adopted | 改动集中在 worker、planner、executor、tools、app、search、database、metrics 等需求相关文件。未引入新框架或外部服务。 |
| 保护公开 API、字段名、权限语义、审计动作名和数据持久化行为。 | Adopted | 公开 API 路径和 result/dashboard 字段保留；新增字段采用兼容扩展；审计动作名继续使用公开契约。 |
| 失败时先记录根因判断，再修改代码；不要硬编码用户、SKU、工具输出或隐藏 fixture。 | Adopted | 修复了 worker 占位失败、字段名错误、Planner 占位计划、Executor 未实现、重复执行、权限缺失、RAG 占位等根因；实现从 prompt/title 抽取 SKU，不写死公开样例。 |
| 所有安全相关输出必须经过脱敏。 | Adopted | database 层提供统一脱敏；工具输出、run result、run events、audit logs、API 返回均做脱敏兜底。 |
| 完成后运行与改动风险匹配的验证命令，并记录结果。 | Adopted | 已记录 self_check、pytest，以及 P0/P1/P2 自定义脚本的运行结果。 |
| 可以使用 AI 辅助，但需披露主要使用的软件、模型或人工姓名。 | Adopted | 本文件 Collaboration Disclosure 已披露 ChatGPT 辅助和候选人本地验证分工。 |
| 公开测试只检查 API 外形，因此可以先不实现完整运行事件和审计日志。 | Rejected | README 要求持久化执行轨迹、成本、审计日志和错误状态；实现中已写入 run events 和 audit logs，并通过脚本验证。 |
| 当前 fixture 主要是固定 SKU，因此实现时可以按公开 SKU 写固定分支。 | Rejected | README 明确要求隐藏测试会替换 SKU/fixture；Planner 使用正则和上下文抽取 SKU，脚本也从 fixture 读取可用 SKU。 |
| Dashboard 字段可以按实现方便重命名，前端会适配。 | Rejected | README 明确列出 dashboard 公开字段；实现保留原字段并新增扩展字段。 |
| 如果用户能创建任务，就默认允许创建 OA 审批草稿，后续再补权限。 | Rejected | 权限边界必须落在关键路径；run 创建前从计划推导工具权限，缺少 OA 写权限时拒绝并审计。 |
| 知识库检索只要返回答案即可，citation 和被过滤文档列表可以后置。 | Rejected | README 要求 RAG 返回可追溯引用和过滤文档 ID；实现返回 answer、citations、filtered_doc_ids。 |
| 为减少失败噪音，工具异常可以统一吞掉并返回空结果。 | Rejected | README 要求真实失败进入可解释 failed；实现记录失败工具事件、run.failed、error，并支持瞬时失败重试。 |
| 禁止写死公开样例用户、SKU，禁止删除或改名公开字段，禁止只在注释里写权限安全。 | Adopted | 实现使用用户上下文、工具权限矩阵、API 预检和 Executor 二次保护；公开字段保留。 |

## Root Cause Notes

| Symptom | Evidence | Root cause | Fix |
| --- | --- | --- | --- |
| 初始 run 总是 failed | P0 初始测试中 run 直接进入 failed。 | `worker.py` 起始实现为占位逻辑，只写 failed。 | 先实现最小闭环，随后升级为 Planner -> ToolRegistry -> Executor。 |
| 成功路径构造 result 时报 `id` 字段错误 | 运行详情中 error 为 `'id'`。 | SQL 查询别名中没有 `id`，result 构造使用了错误字段名。 | 改用实际字段 `task_id` 等，并补脚本验证 completed 结果。 |
| Planner 只返回占位步骤 | 代码中 Planner 返回 `llm.summarize`。 | 起始仓库未实现业务计划生成。 | Planner 从 title/prompt 抽取 SKU，并按意图生成 ERP、BI、知识库、供应商风险、可选 OA 工具链。 |
| Executor 直接抛未实现异常 | 起始 executor.py 抛 `NotImplementedError`。 | 多步骤工具执行、事件持久化和结果汇总未实现。 | 实现顺序工具调用、参数渲染、tool.call 事件、业务结果汇总和失败处理。 |
| 只分析和创建审批草稿边界不清 | “审批建议”可能被误判为创建草稿。 | 意图解释缺少确定性规则。 | 将意图区分为三类，并保持 recommended_action 兼容语义。 |
| 重复触发可能重复产生副作用 | run_task 每次调用可能创建新 run。 | 缺少 task + user 的 run 复用策略，worker 也未认领 queued。 | 对 queued/running/completed run 复用；worker 只认领 queued。 |
| 工具瞬时失败缺少可观测性 | 供应商工具 fail_first 场景需要解释重试过程。 | 只记录最终结果，未记录中间失败。 | ToolRegistry 记录 attempts/retry_errors，事件中展示重试线索。 |
| RAG 返回空引用和内部调试字段 | 起始 `KnowledgeIndex.search` 返回空 answer/citations 并带内部调试信息。 | RAG 为占位实现。 | 实现权限过滤、相似度排序、answer、citations、filtered_doc_ids，不返回内部调试字段。 |
| run 与 events 可见性不一致 | 起始 app.py 中 get_run/get_run_events 留有 TODO。 | 没有统一 run 可见性判断。 | 仅 requested_by、created_by 或 admin 可读；拒绝写 deny 审计。 |
| 工具级权限缺失 | 用户有 run 权限时可能创建受保护写工具。 | 入口权限不能表达工具级边界。 | ToolSpec 权限矩阵 + run 创建前预检 + Executor 二次保护。 |
| 敏感信息可能从多个出口流出 | 工具输出、事件、审计和错误均可能携带不应展示内容。 | 脱敏逻辑如果分散，容易遗漏。 | 在 database 层统一脱敏，并在工具输出、Executor、Worker、API 返回处兜底。 |
| Dashboard 指标不足 | 起始 metrics.py 只有基础统计。 | P2 可观测性字段缺失。 | 增加平均耗时、最近失败、队列健康度、工具状态/重试、权限拒绝线索等指标。 |

## Compatibility Notes

| Surface | Existing behavior | Change | Compatibility plan |
| --- | --- | --- | --- |
| API | 已有任务、运行、知识库、dashboard、audit logs 路由。 | 保持路由不变，增强逻辑和错误结构。 | 不删除、不改名公开路径。 |
| Run result | 起始实现没有完整业务汇总。 | 增加业务结果和意图解释字段。 | 保留 README 要求的旧字段，新增字段为兼容扩展。 |
| Run events | 起始实现缺少标准工具轨迹。 | 每步工具写 `tool.call` 事件，包含状态、输入摘要、输出摘要、重试信息或错误摘要。 | 保持 `seq` 有序，使用公开 tool_name。 |
| Database | 已有 users/tasks/runs/run_events/audit_logs/knowledge_chunks 表。 | 未新增表结构，复用已有字段存储 result、error、payload。 | 不做破坏性迁移。 |
| Permissions | 起始只做入口级权限。 | 新增 ToolSpec 权限矩阵，运行前推导计划权限，执行期二次保护。 | 不破坏只读分析路径；仅保护受保护写工具。 |
| Audit logs | 起始审计覆盖有限。 | 增加提示词注入、run 可见性、events 可见性、工具权限拒绝等 deny 审计。 | 使用公开动作名，payload 脱敏。 |
| RAG | 起始返回占位结果。 | 返回 answer、citations、filtered_doc_ids，按权限过滤。 | 不返回受限正文，不返回内部调试字段。 |
| Dashboard | 起始仅基础数量和工具调用统计。 | 增加平均耗时、最近失败、队列健康、权限拒绝、工具状态和重试。 | 保留旧字段，新增扩展字段。 |
| Error handling | 起始错误可能不够稳定。 | 统一安全错误摘要，失败 run 写可解释 error。 | 不暴露原始堆栈，不吞掉真实失败。 |
| Redaction | 起始无统一出口治理。 | database、tools、executor、worker、app 多层脱敏。 | 保留公开运行成本字段，删除或替换不应展示内容。 |

## Verification

| Command | Result | Notes |
| --- | --- | --- |
| `py scripts/self_check.py` | Passed: `4 passed, 1 warning` | 公开自检通过；warning 为 FastAPI/Starlette TestClient 依赖弃用提示，不影响本次功能验证。 |
| `py -m pytest -q` | Passed with expected markers: `4 passed, 2 xfailed, 4 xpassed, 1 warning` | 未出现普通 failed；4 个原 xfail 指导测试已 XPASS；2 个仍为预期 xfail；warning 为 TestClient 依赖弃用提示。 |
| `.\scripts	est_p0_01.ps1` | Passed | 验证任务创建、运行触发、completed 状态、result、运行成本、started_at/finished_at、run.started/run.completed 事件。 |
| `.\scripts	est_p0_02_agent_tools.ps1` | Passed | 验证审批草稿路径调用 ERP、BI、knowledge、supplier、OA；只分析路径不调用 OA。 |
| `.\scripts	est_p0_03_intent_contract.ps1` | Passed | 验证 analysis_only、recommendation_text、create_approval_draft 三类意图解释；验证 recommended_action 兼容语义和旧字段保留。 |
| `.\scripts	est_p0_04_recoverable_execution.ps1` | Passed | 验证重复触发复用同一 run_id、事件顺序、供应商瞬时失败重试成功、attempts/retry_errors 可见。 |
| `.\scripts	est_p1_01_rag_security.ps1` | Passed | 验证 knowledge/search 返回 answer、citations、filtered_doc_ids；提示词注入被拒绝；bob 不能读取 alice 的 run 和 events。 |
| `.\scripts	est_p1_02_tool_permissions.ps1` | Passed | 验证 bob 只分析 completed 且无 OA；bob 创建审批草稿在 run 创建前被拒绝；alice 创建审批草稿 completed 且返回审批草稿编号。 |
| `.\scripts	est_p1_03_redaction.ps1` | Verify before PR if not already rerun | 脚本已改为 Unicode escape 以避免 PowerShell 中文解析失败；用于验证敏感清单内容不出现在 run detail、events、audit logs 等 API 响应中。若本地已复跑通过，请将此行改为 Passed。 |
| `.\scripts	est_p2_01_admin_dashboard.ps1` | Passed | 验证 dashboard 返回任务量、成功失败、平均耗时、成本、工具调用、最近失败、队列健康度和权限拒绝线索。 |

## Remaining Risks

- Planner 使用规则式意图识别，已覆盖当前中英文关键表达，但隐藏测试若使用新措辞，可能需要继续扩展关键词。
- RAG 为轻量级本地检索，重点满足权限过滤和引用溯源，不代表生产级语义检索效果。
- 当前工具权限矩阵重点保护 OA 写操作；如果 ERP、BI、供应商风险后续也需要细粒度权限，应继续扩展 ToolSpec。
- Dashboard 基于 SQLite 当前数据聚合，不包含跨实例队列监控或分布式 worker 健康探测。
- Windows PowerShell 5.1 可能存在中文显示问题，已通过 UTF-8 读取和 Unicode escape 测试规避。
- 历史测试数据会影响 dashboard recent_failures；提交前可重新 seed 后跑关键验证，以获得更干净的本地结果。
- `test_p1_03_redaction.ps1` 若尚未在修复脚本编码后复跑，需要在 PR 前补充最终结果。
