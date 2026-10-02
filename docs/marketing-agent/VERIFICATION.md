# 原生营销岗位交付与验收记录

记录日期：2026-10-02。实现保留在本地 `codex/marketing-agent` 分支。
实现起点：`326eab3b7d804a22448ca258d07c8a0fd41e1e7e`；最终代码：
`b153819f7d3865a8c42fc9a3e57e937d2416c911`。本记录是该代码之后的文档交付，不表示发布或合并。

## 交付范围

DeerFlow 的同一个 Lead 使用原生营销工具理解业务、结合受众和外界证据、探索候选、交付作者正文并
记录真实用户反馈。内容地图保存工作中发现的关系，创意探索、独立冷读、比较与局部编辑均可选。
没有固定入门链，也没有新增常驻营销大脑。组织只保留岗位与权限引用。

三条实际数据库旅程覆盖 TikTok 直播机构、FDE 培训、营销系统自我营销。先探索，再补受众、保存和
确认方向，继续使用早期候选形成正文并记录反馈；保存时无需重复业务。标准用例、来源限制与操作方法
见 [使用指南](MARKETING_POSITION_AGENT.md)。调度复用既有 scheduler；默认复盘已有证据，配置的
搜索/网页工具可补材料，没有自动跨平台热点采集器或完整营销调度配置 UI。

## 验证结果

| 验证 | 结果 | 说明 |
| --- | --- | --- |
| 每项实施任务审查 | 9 项完成 | 分别核对要求和代码质量 |
| 最终整分支审查及一次修复复审 | 6 项全部关闭 | 无新增 Critical/Important 问题，无遗留审查问题 |
| 最终针对性回归 | 681 passed，1 warning，31.43 秒 | 营销、SQL 回滚、来源恢复、受众变化、调度、权限与提示词合同 |
| 最终完整后端离线回归 | 12,940 passed，19 failed，73 skipped，18 warnings，547.56 秒 | 退出码 1；19 个失败编号与原始底座复测完全一致 |
| 格式与静态检查 | 通过 | Ruff 检查/格式检查，1,422 个文件；差异空白检查通过 |
| 提示词预算 | 4,111 / 5,000 bytes | 阈值未放宽 |
| 后端指南预算 | 24,435 / 24,576 bytes | 详细合同迁至营销模块指南，阈值未放宽 |

最终离线回归命令（从 `backend/`）：

```sh
DEER_FLOW_AUTH_DISABLED=0 PYTHONPATH=. PYTHONIOENCODING=utf-8 PYTHONUTF8=1 \
  uv run --no-sync pytest -m 'not live' tests/ -q
```

针对性回归命令（从 `backend/`）：

```sh
uv run pytest tests/test_marketing*.py tests/evals/test_marketing_position_evals.py \
  tests/test_lead_marketing_position_behavior.py tests/test_incubation_ledger.py \
  tests/test_account_direction*.py tests/test_account_audience_runtime.py \
  tests/test_scheduled_task*.py tests/test_thread_meta*.py \
  tests/test_agent_core_prompt_candidate.py tests/test_agent_guidance_check.py \
  tests/test_input_sanitization_middleware.py tests/test_incubation_content_run.py \
  tests/test_incubation_brief_runtime.py -q -m 'not live'
```

完整离线日志 SHA-256：
`4b8f2f47135e216a0d153e9949712d707cd14d6dac935b68253a4966a319fb1e`。
临时工作目录按实施流程清理；本记录保留结果、复现命令和失败编号，不将临时日志作为产品资产。

## 原始底座失败对照

首次完整执行曾有测试 helper 导入问题，已修复，未跳过测试。随后完整回归为 12,918 passed、
22 failed、76 skipped。独立诊断在仓库外提取起点的完整源码，复用当前解释器、依赖与环境，
验证实际导入的是起点源码后，只重跑这 22 个失败编号：19 failed、3 passed，9.46 秒。
三项本分支回归是提示词预算、指南预算和新权限标签净化覆盖，均在最终修复中关闭。
最终完整执行的失败编号与这 19 项逐一相同，没有新增失败。

起点复测不是完整起点回归，也不证明其他环境会失败。没有修改 DNS 安全、代理、配置或 provider
行为来使测试变绿。以下分类来自实际错误，MCP 代理原因只是可能解释，未被独立证明。

| 类型 | 数量 | 实际表现 |
| --- | --- | --- |
| DNS/URL 校验敏感 | 16 | 当前环境将 `example.com` 解析为 `0.0.0.0`，既有 URL 安全校验先拒绝，测试替身的浏览器/读取器未执行 |
| 缺少本地配置 | 2 | 找不到根目录 `config.yaml`，预检/能力测试未到达业务断言 |
| 本地 MCP 服务 | 1 | OpenViking 测试服务发现收到 HTTP 502，工具集合为空 |

完整失败编号（均位于 `backend/`）：

```text
tests/test_browser_automation.py::TestBrowserTools::test_navigate_returns_snapshot
tests/test_browser_automation.py::TestBrowserTools::test_navigate_emits_screenshot_artifact_and_browser_view
tests/test_browser_automation.py::TestBrowserTools::test_navigate_screenshot_failure_does_not_break_action
tests/test_browserless_client.py::TestBrowserlessTools::test_web_fetch_tool_success
tests/test_browserless_client.py::TestBrowserlessTools::test_web_fetch_tool_warns_on_target_error_status
tests/test_browserless_client.py::TestBrowserlessTools::test_web_fetch_tool_no_warning_for_normal_target_status
tests/test_browserless_client.py::TestBrowserlessTools::test_web_fetch_and_web_capture_tools_agree_on_target_error_warning
tests/test_content_intelligence_tool.py::test_content_world_fetch_prefers_local_public_page_reading
tests/test_content_intelligence_tool.py::test_content_world_fetch_uses_configured_reader_when_local_reading_fails
tests/test_crawl4ai_tools.py::TestCrawl4AiTools::test_web_fetch_tool_success
tests/test_crawl4ai_tools.py::TestCrawl4AiTools::test_web_fetch_tool_truncates_to_4096
tests/test_crawl4ai_tools.py::TestCrawl4AiTools::test_web_fetch_tool_passes_configured_filter
tests/test_crawl4ai_tools.py::TestCrawl4AiTools::test_web_fetch_tool_invalid_filter_falls_back_to_fit
tests/test_fastcrw_tools.py::TestWebFetchTool::test_fetch_uses_web_fetch_config
tests/test_fastcrw_tools.py::TestWebFetchTool::test_fetch_returns_error_when_no_content
tests/test_fastcrw_tools.py::TestWebFetchTool::test_fetch_returns_error_string_on_exception
tests/test_harness_business_e2e_lab.py::test_full_agent_preflight_freezes_only_one_candidate_difference
tests/test_openviking_mcp_integration.py::test_openviking_http_mcp_discovers_exposes_and_calls_native_tools
tests/test_user_profile_tool.py::test_profile_tool_is_a_lead_capability_with_a_narrow_schema
```

## 最终审查关闭的问题

1. Bootstrap 私下准备后，以一次 SQL 事务提交。失败整批回滚，不删除并发写入的其他记录。
2. 从同范围原生回执和真实用户消息恢复业务来源，最新保存意图与业务事实分开。
3. 早期候选可继续补受众/方向；替换已绑定上下文则要求明确的新修订。
4. 新增 `marketing_work` 权限标签纳入输入净化和直接回归测试。
5. 生产提示词保留简短能力与权限指引，恢复原有预算。
6. 深度开发合同迁至营销模块指南，恢复原有后端指南预算。

## 实施取舍（Rulings I made）

以下是临时台账的全部 13 项取舍，按发生顺序保留，括号内说明判断错误时的回退代价。

1. 保留已有 MarketingLoop 原型，在其上实现新工作语义，避免丢失既有工作。（需替换或移除原型集成。）
2. 在 0017 后增加可空字段迁移 0018，保持旧数据兼容。（需调整迁移编号及升级/降级关联。）
3. 将先前未提交的营销包导出随首个消费者一起提交，明确文件归属。（需移除导出并调整导入。）
4. 将补充会话作为产品方向增补，已完成模块继续保留，再补创意能力。（需按新方向重做相关模块。）
5. 增加可选探索、独立冷读和局部编辑，最多三条路线，保存谱系且不伪造效果。（需撤回或重做创意模块。）
6. 通过同一 Lead 的原生工具开放信号和创意服务，避免只有未使用的库。（需移除工具和提示词引用。）
7. 起号工具把简报交回 Lead；正式正文采用模型作者原文，定性评审与真实反馈分开；有证据的间接连接不要求关键词重合。（需恢复工具响应和正文适配方式。）
8. 从提交中移除误入的临时报告，验收证据保留到交付。（可从既有历史恢复报告。）
9. 保留调度的确定性基线，由正常启动的 Lead 另存语义复盘；调度只负责生命周期和来源。（需撤回复盘上下文接入，保留租约/通知。）
10. 在实际生产提示词放简短营销规则，不强制修改冻结实验材料。（需迁移指引并重新核对预算。）
11. 区分来源发布时间与采集时间；缺少发布时间时明确限制，兼容旧记录。（需调整可选字段和时间窗筛选。）
12. 恢复测试目录 helper 导入兼容，保留统一夹具包。（需修改测试包组织或导入，生产运行不受影响。）
13. 将起点也能复现的 19 项失败保留为环境/底座问题，未弱化安全或改无关配置来取全绿。（真实使用前仍需诊断配置与来源连通性，不能宣称全套通过。）

## 验收边界

三条旅程使用真实 Agent graph、原生工具与临时 SQLite，模型判断和正文是脚本替身。
它们证明接续、权限、来源、原文保存、事务及工件谱系，不证明真实模型会发现好方向、独立冷读质量、
局部修改的语义保持、用户采用、涨粉或转化。并发验证使用 SQLite；没有真实 PostgreSQL 验收、
真实模型业务调用或生产故障演练。

下一阶段应在实际配置可用后，对三种业务和未参与开发的案例试跑真实模型，保存上下文、工具轨迹、
作品、用户修改量、成本和采用反馈，检验“首轮小改可用”的目标。当前结果不能作为“已经八十分”的证据。

### RoleOS 身份同步验收边界

Marketing 的 `RoleOSBinding` 已在原生 Gateway 做窄边界验收：内部启动器可提交固定 Marketing
employee identity，绑定锁定 thread、assistant 和 source revision，并以 server-owned 值注入
`runtime.context`；普通客户端或 config 输入中的同名字段会被剥离；公司、成员、线程或 assistant
不匹配会拒绝。该绑定与 `PositionRef` 分离，只映射部门字段，不改变原有 position/account 语义。
Marketing ↔ Guild 的真实 peer gate、真实 run receipt、成果交付与重启接续仍待后续隔离验收，
因此本批次不构成跨项目协作上线证明。
