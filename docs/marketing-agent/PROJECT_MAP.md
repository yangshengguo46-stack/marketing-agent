# 三项目地图与营销—销售交接

## 项目边界

| 项目 | 路径 | 当前用途 | 审计结论 |
| --- | --- | --- | --- |
| TikTok 公会 | `/Users/yangyucheng/Documents/ChatGPT/Tiktok公会` | 公会业务入口、DeerFlow 集成与工作台 | 顶层仓库在 `codex/pre-device-audit`，审计时干净 |
| DeerFlow runtime | `/Users/yangyucheng/Documents/ChatGPT/Tiktok公会/.runtime/deer-flow` | TikTok 公会实际运行代码 | detached HEAD，已有 Creator Agent、persona、relationship、guild 页面等未提交改动；本次不叠加营销改动 |
| 营销 Agent | `/Users/yangyucheng/Documents/ChatGPT/营销agent` | 营销岗位、业务事实、受众、选题、正文与反馈闭环 | `codex/marketing-agent` 是干净基线；本次能力落在这里 |
| 原生 Agent 组织 | `/Users/yangyucheng/Documents/ChatGPT/原生agent组织` | 岗位、权限与组织边界的设计文档 | `master` 以架构文档为主；不承载本次营销业务逻辑 |

## 当前营销闭环

`MarketingLoop` 接受业务名称、业务承诺、可选 Offer，以及受众、需求和场景。趋势信号会按确定性适配度排序：Offer/承诺占 0.4，受众需求占 0.3，受众占 0.2，使用场景或行为占 0.1。最高匹配机会进入正文生成；低匹配机会保留为 `collect_context`，提示先补事实。

每次运行仍只产生一份内部结果，不自动发布。结果新增 `sales_handoff`，包含来源机会、受众、需求、Offer、触发条件、跟进建议和资格问题。明确 Offer 时状态为 `ready`；只有泛化业务承诺时状态为 `needs_context`，销售需要先补 Offer 或场景事实。

## 营销交给销售的边界

1. 营销负责把业务事实和受众需求转成可验证的内容机会，并产出草稿与定性评审。
2. 当用户对机会产生明确兴趣或回复时，营销结果里的交接卡作为销售的只读上下文；它不会发送消息、创建线索或代表销售承诺成交。
3. 销售先用交接卡中的资格问题确认需求和使用场景，再由
   `qualify_sales_handoff` 根据显式事实返回资格状态和一个下一步动作。
   缺事实时只追问一个边界问题；拒绝或不匹配时停止；四项事实齐备时才返回
   `qualified/present_offer`。营销反馈仍通过原有 `record_marketing_feedback`
   链路单独记录。

## 验证入口

```bash
cd /Users/yangyucheng/Documents/ChatGPT/营销agent
backend/.venv/bin/python -m pytest backend/tests/test_marketing_loop.py -q
backend/.venv/bin/python -m pytest backend/tests/test_marketing_sales.py -q
backend/.venv/bin/python -m pytest backend/tests/test_marketing_loop_lineage.py backend/tests/test_marketing_position_bootstrap.py backend/tests/test_marketing_creative_work.py backend/tests/test_marketing_signal_review.py -q
```

这条能力使用短语匹配做离线、可复现的排序，不把匹配分数当作真实转化率，也不替代真实平台数据或销售判断。
