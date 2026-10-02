# 原生营销岗位使用与验证

DeerFlow 的同一个 Lead 负责理解用户、做营销判断、选择工具和交付结果。营销岗位提供可追溯的工作帧、
事实绑定和可选能力，没有另一个常驻营销大脑，也不要求先完成内容地图。

## 从一次对话开始

安装沿用 [README](../../README.md) 与 [Install](../../Install.md)。从仓库根运行 `make dev`，
浏览器打开 `http://localhost:2026`；配置是根目录 `config.yaml` 与 `extensions_config.json`。
使用已有模型配置，原生营销工具已注册在 Lead 工具集合中，由模型按需选择。

以下三条原话也是唯一的标准起号夹具：

| 用户输入 | 主体事实来源 | 首轮限制 |
| --- | --- | --- |
| 我是做 TikTok 直播机构的，怎么起号？ | 用户原话，`user_business` | “机构”不自动等于服务新主播或具体地区、预算、成绩 |
| 我做 FDE 培训，想知道应该怎么起号。 | 用户原话，`user_business` | 缩写核实材料是词项证据，不是用户能力或客户事实 |
| 这个营销系统要如何为自己起号？ | 服务端 `HostProductProfile`，`agent_self` | 只宣传产品实际能力；用户自己的业务和成绩不能变成产品事实 |

`bootstrap_marketing_position` 返回临时简报给同一个 Lead，再由 Lead 输出用户可读判断。
默认零写入，即使隐式项目/账号尚未存在。受众、预算、渠道、效果未知时不能静默补齐；
后续用户明确补充或选择受众后，才能交付正式内容。服务端绑定决定项目、账号和岗位，聊天里写
“改用某账号”不能授予跨账号权限。临时主体从同范围原生 bootstrap 回执及最初 Human 原话恢复，
已有主体/受众则从台账及准确父回执恢复。“业务描述 → 补受众 → 请保存当前账号方向候选”无需重述业务；
最新消息表达保存意图，不会替换业务事实，助手总结不能成为用户事实。

## 保存、确认、创作和反馈

用户明确要求保存后得到 `account_direction_proposal`；可回复“确认方案一”，或展示的精确
`确认方向 <提案编号> <选项编号>`。只有最近真实用户选择匹配当前提案/选项，才保存
`account_direction_version`。模型自己的确认、历史消息、否定、条件和后台运行都不能确认。

复盘形成选题后，Lead 实际展示标题，用户可回复“采用这条，写正文”或“采用《标题》，写正文”。
多条可按实际显示的编号选择；服务器验证显示与原生回执的映射，含糊、未展示、失效和伪造回执拒绝。
精确 `批准选题 <工件编号>` 仍兼容。采用形成新的 `approve` 帧，保留原复盘帧和信号快照。

也可直接说“帮我写一稿”或“能帮我写一稿吗”。有选定受众时，无需先确认方向/地图即可一次性创作。
创建授权校验完整的具体写作请求；状态问句、概念问句、延后、条件或停止指令不能开启保存。
当前中文语法有界，未知自由尾部约束会保守拒绝，Lead 可请用户明确要求。

创意探索可选，最多三条路线、九个短样本；也可直接交付。受众未知时的候选可在补受众、确认方向后继续冷读、比较和编辑，保留原始谱系并链接当前事实。若替换或移除已绑定的受众/方向，需明确生成关联旧候选的新修订，不能静默复用。
独立盲读只收到候选编号、标题和样本，不见作者理由、业务上下文、记忆或历史。
比较保存专业判断、选择和分歧；局部编辑记录源候选、保留核心、缺陷、请求改动、修订原文和改动日志。
核心字段相等只是结构约束，语义保持仍需独立评估。

`run_marketing_loop` 接受 Lead 的实际 `ContentDraft` 和必需的 `QualitativeReview`，选定开发稿时正文
必须完全一致，包括空白/换行。生产不以模板替换正文，也不靠非空正文计质量分，定性分数为空。
正式链是 `topic_brief -> message_plan -> draft_version(stage=base)`，`marketing_authored_work` 另存
作者正文和定性评审。内部候选地图/阅读工件可能存在，但无需事先确认地图，`content_map_used=false` 仍可交付。

用户看过真实正文后回复“这版开头具体，但结尾还可以短一点”，`record_marketing_feedback` 读取最近原话
和准确交付回执，另存 `marketing_feedback`，保留原始空白、原工作帧、主体和交付父级。
它不生成新稿、不产生评分，模型定性评审不能冒充真实用户反馈。

## 证据与调度设置

默认后台复盘读取当前 owner/project/account 台账已有 `signal_evidence`。原生读取/复盘最多取 64 条，
单次记录 1–32 条。材料含来源、实际观察时间、可信度和范围；`source_published_at` 只在来源支持时提供。
时间窗优先用来源发布时间，旧记录回退观察时间；新记录缺少来源时间会记限制，不能无条件称最近热点。
低可信度、无关、过期、无材料不能提升成可推荐选题。间接类比允许，但必须绑定具体信号和精确引文。

已配置的 `web_search` / `web_fetch` 可为原生 Lead 补材料。`read_aihot_signals` 还可读取本机 AIHOT
的结构化公开动态；它只返回外部资料，不写台账、不生成选题。Lead 选择实际使用的条目后，再经
`record_marketing_signals` 保存，并由 `review_marketing_signals` 判断与当前业务和受众的相关性。
AIHOT 的采集、精选和摘要不等于完整平台覆盖、趋势成立或传播有效；重要事实仍需回到原文核对。
AIHOT 地址由 `AIHOT_BASE_URL` 配置，默认 `http://127.0.0.1:3001`。

定时执行使用持久数据库，在根目录 `config.yaml` 设置后重启 Gateway：

```yaml
database:
  backend: sqlite
  sqlite_dir: .deer-flow/data
scheduler:
  enabled: true
  poll_interval_seconds: 5
  lease_seconds: 120
  max_concurrent_runs: 3
  min_once_delay_seconds: 60
```

生产可使用已配置 PostgreSQL。Gateway 启动沿用迁移入口，`0018_scheduled_task_marketing_binding`
保存可空绑定编号。开启 scheduler 不会自行创建营销绑定/任务。

先由受信任服务端集成建立绑定，当前没有公开“创建营销绑定”接口或完整组织配置 UI。
核验 owner 的项目、逻辑账号、线程，线程服务端 `incubation_project_id` / `incubation_logical_account_id`
必须匹配。正常运行或受信任服务端维护这些元数据；前端 metadata PATCH 和聊天 prompt 不能替代绑定。
主体/受众准备后，用现有台账保存如下工件；envelope 的 owner/project/account 是权威范围：

```python
# 受信任服务端集成；repository、project、logical_account 已核验 owner。
from datetime import UTC, datetime
from deerflow.incubation.contracts import ArtifactEnvelope

binding = ArtifactEnvelope.seal(
    project=project,
    logical_account=logical_account,
    artifact_type="marketing_schedule_binding",
    version=1,
    payload={
        "position_id": "marketing-position",
        "signal_scope": ["culture"],  # 示例：替换为本账号授权证据的精确标签
        "review_window_hours": 48,
        "notify_channel": "thread",
    },
    created_at=datetime.now(UTC),
    source_thread_id=verified_thread_id,
    source_run_id=verified_setup_run_id,
)
binding = await repository.put_artifact(binding)
```

兼容工件类型 `marketing_position_binding`。窗口支持 1–168 小时，默认 48；范围按标签匹配，忽略大小写
和额外空白。这个片段是服务端接入示例，不能通过公开 HTTP 直接写台账或自授账号范围。

使用已登录会话调用 `POST /api/scheduled-tasks`，将示例值换成真实线程和绑定编号：

```json
{
  "thread_id": "已验证的现有线程编号",
  "context_mode": "reuse_thread",
  "title": "每日账号信号复盘",
  "prompt": "按已授权范围复盘信号",
  "schedule_type": "cron",
  "schedule_spec": {"cron": "0 9 * * *"},
  "timezone": "Asia/Shanghai",
  "marketing_binding_artifact_id": "服务端返回的真实工件编号"
}
```

`prompt` 是 API 必填字段，但绑定营销任务使用固定内部复盘指令，这段文字不选择范围。
仅支持 cron + reuse_thread。创建/更新检查 owner、绑定和线程项目/账号，任务只存绑定 ID。
通过 `/workspace/scheduled-tasks` 或 `GET /api/scheduled-tasks` 查看；
`GET /api/scheduled-tasks/{task_id}/runs` 查看运行记录，`PATCH /api/scheduled-tasks/{task_id}` 更新设置，
`POST /api/scheduled-tasks/{task_id}/pause` 暂停、`/resume` 恢复。已有绑定更新时再次核验。
营销复盘不支持手动 `/trigger`，不能绕过内部 scheduler 标记。

调度复用 `ScheduledTaskService.dispatch_task -> launch_run -> RunManager`，内部注入非交互模式、
绑定编号、任务编号、持久到期时间槽。后台工具上限是原生读取/记录/复盘与配置的网页/搜索，
没有确认、发布、shell、用户反馈或澄清工具；需要选择时返回提案或阻碍。
耐久回调 `signal_review_run` 是词面基线，Lead 的 `signal_review_refinement` 是独立定性判断。
同槽基线已保存则链接准确基线；否则保留绑定/时间槽/证据，不能宣称替换基线。二者分歧没有自动仲裁。
线程通知入库前原子核验 owner/项目/账号，范围变化时不通知。

## 故障、恢复与组织接口

现有 scheduler 租约、运行记录和恢复负责派发，`overlap_policy=skip` 数据库唯一约束阻止同任务并发活动运行。
业务回执由绑定、owner、任务和持久到期时间槽标识；同槽重试读取已存回执，不按新 run_id 再取证。
新时间槽仍是新复盘；租约恢复不代表外部动作成功。

台账不可用、父哈希失配、跨账号引用、失效提案拒绝保存；显式 bootstrap 先私下准备，再原子提交工件与隐式范围；失败整批回滚，不删除其他并发工作。
缺 provider、主体或材料时留下明确限制/阻碍。读取工件和运行记录定位，修正服务端事实或绑定后恢复任务，
不要删除历史回执绕过幂等或把失败标为成功。离线评估验证重建 repository/factory 后复用同槽 SQLite 回执；
真实 Gateway 崩溃、多进程恢复仍由现有 scheduler 回归覆盖，不是本次做过的生产故障演练。

`PositionRef` 预留 `organization_id`、`department_id`、`position_template_id`、`position_id`、`assignment_id`；
`RoleAuthority` 表达岗位使命、可读/写范围和动作审批。未来组织系统可传已验证引用，本次没有组织数据库、
员工登录、管理 UI 或多个常驻部门 Agent。岗位引用不是聊天能自授的权限。

范围内研究、临时判断、探索和用户明确请求的本地正文无需反复审批。方向确认需真实用户选择；后台只提出
选题或阻碍。发布、私信、投放、付款、删除、身份变更继续受已有不可逆动作合同和真实回执约束。
本岗位工具不新增发布/制作接口；视频仍需显式格式、ProductionPlan、费用报价/批准与 QC。

## 离线结构评估与真实业务验收

最终验收为 681 项针对性检查通过；完整后端离线回归为 12,940 passed、19 failed、73 skipped。
19 个失败编号与原始底座复测一致，完整命令、分类及验证边界见 [交付验收记录](VERIFICATION.md)。

```sh
cd backend
PYTHONPATH=packages/harness uv run pytest tests/evals/test_marketing_position_evals.py -q
# 导出每例实际字段与父编号：
PYTHONPATH=packages/harness uv run pytest tests/evals/test_marketing_position_evals.py -q \
  -o junit_family=xunit1 --junitxml=/tmp/marketing-position-evals.xml
```

三例导入唯一 `MARKETING_POSITION_CASES`，用临时 SQLite 保存真实链路。初始请求没有受众猜测，后续
明确 Human 消息和来源工件才加入受众；先探索、再补受众、只说保存指令，随后确认方向并继续原候选。bootstrap 与正文交付经实际 Agent graph 和原生工具往返；其余
`.ainvoke` 保留 AI ToolCall、成功 ToolMessage、实际显示和 Human 来源。模型输出是脚本替身；
服务、帧、确认、信号过滤、创意比较/编辑、正式产物和存储均真实执行。

报告字段为 `case_id`、`frame_speech_act`、`subject_kind`、`proposal_status`、`artifact_parent_ids`、
`approval_required`、`side_effects`、`limitations`，从实际工件/回执读取。`proposal_status` 对应起号帧
provisional 状态，`approval_required` 读取 TopicProposal 的 `requires_user_confirmation`；保存副作用
列为实际工件种类，没有远程发布或真实费用。

7 项结构集成覆盖三例全旅程、无方向一次性创作、存储回放、prompt 账号选择、主体隔离、不支持的趋势、
主动发布权限拒绝。相关回归为 552 passed / 2 failed；两项是此前已有的
`test_content_world_fetch_prefers_local_public_page_reading`、
`test_content_world_fetch_uses_configured_reader_when_local_reading_fails`，本次未改其实现。
全套收集曾暴露 `tests/__init__.py` 使旧 helper 路径丢失；仅恢复测试目录导入兼容，另有三条真实 helper
导入回归。基础 fixture 仍通过包路径导入，没有忽略或绕过原测试。

脚本模型发出预先写好的判断和正文，只证明接续、事实/权限、原文、来源和持久谱系，不证明真实 Lead
自行选择能力、语义保持、盲读质量、用户采用、涨粉或转化。本次没有真实模型业务验收。
后续需另行授权真实模型调用：全新账号/会话原样输入三例及未参与开发案例，保存完整模型可见上下文、
原生轨迹、工件、Token/耗时；独立评阅与实际用户分别评价事实、方向、样本和采用。
模型评价不等于用户反馈，一次样本不能晋级为生产质量结论。

### RoleOS 员工身份绑定

Marketing 原生 Lead 可以接收一个由已认证内部启动器提供的 `RoleOSBinding`。绑定固定
`company_id=roleos`、`department_id=marketing`、`source_role=marketing`、`member_id=marketing`、
`native_owner_id=roleos:marketing` 和 `assistant_id=lead_agent`，同时锁定本次运行的 `thread_id`
与 `source_revision`。Gateway 只接受 `start_run(..., roleos_binding=...)` 这一内部入口；普通客户端的
`context`、`configurable` 和 metadata 中同名字段会被清除。绑定只写入 `runtime.context`，不进入
PositionRef、项目/账号台账或可持久化 configurable 状态。

绑定对 PositionRef 的映射只补充 `department_id=marketing`，保留已有 position、project、logical account
和 owner 语义。RoleOS 与 Marketing 的真实 peer gate 仍待后续隔离验收，本批次不宣称跨项目协作已上线。
