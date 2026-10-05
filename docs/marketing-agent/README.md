# DeerFlow 原生营销岗位

营销能力由同一个 Lead 按当前任务调用。工作语义、服务端账号绑定、事实和审批回执约束保存与执行；
起号、信号复盘、创作探索、一次性正文和反馈都不是固定入门流水线。

完整使用、调度接入、恢复和评估说明见 [原生营销岗位指南](MARKETING_POSITION_AGENT.md)。
最终代码审查、完整回归与已知环境失败见 [交付验收记录](VERIFICATION.md)。
三个相关项目的边界、当前 Git 状态和营销到销售的交接契约见 [项目地图](PROJECT_MAP.md)。

起号从业务价值和受众问题出发，再形成账号方向与内容。台账里的逻辑账号只隔离资料和版本，
首次探索不要求用户已经拥有或登录社交平台账号。本机开发试用可在根目录 `.env` 设置
`DEER_FLOW_AUTH_DISABLED=1`，重启前后端后使用统一的 `default` 资料空间。

- 首轮起号可只交付临时判断，受众、预算、渠道和效果保持未知；系统自我营销只读取 `HostProductProfile`。
- 明确保存产生待确认方向提案；真实用户选择才产生确认版本。
- 外部材料保存为来源证据，相关性判断与受众效果分开；选题采用要有实际展示和原生回执。
- 创意路线、短样本、独立盲读和局部编辑均可选。正式正文保存 Lead 提交的原文，真实用户反馈另存。
- 后台复盘复用现有 scheduler，默认读取存储证据；Lead 可按需读取 AIHOT 的外部趋势，再决定是否记录为账号证据。

`MarketingLoop` 是内容交付能力接缝。生产原生工具使用作者正文和定性评审；类的默认生成器、数值检查和
内存反馈适配器只供显式测试/演示，不代表真实模型能力、受众反馈或传播效果。它现在也能接收可选
Offer 与受众场景，按业务—受众适配度确定性排序机会，并返回只读的 `sales_handoff` 交接卡；没有明确
Offer 时会标记 `needs_context`，不会把业务承诺误当成可销售产品。

销售接续现在由 `deerflow.marketing.sales.qualify_sales_handoff` 提供一个纯本地、
确定性的判断边界。调用方必须提交显式的需求确认、解释许可、匹配确认和时间信息；
它只返回 `qualified`、`needs_context`、`not_a_fit` 或 `paused`，以及下一步
`present_offer`、`ask_question` 或 `stop`。该函数不发送消息、不创建线索、
不发布内容，也不把自由文本猜测成资格事实。

离线结构评估入口：

```bash
cd backend
PYTHONPATH=packages/harness uv run pytest tests/evals/test_marketing_position_evals.py -q
```


实现计划与设计见 [实施计划](../superpowers/plans/2026-10-01-marketing-position-agent.md) 和
[设计](../superpowers/specs/2026-10-01-marketing-position-agent-design.md)。
