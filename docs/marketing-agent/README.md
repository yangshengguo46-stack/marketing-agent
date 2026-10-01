# Marketing Agent 第一条闭环

营销 Agent 作为 DeerFlow 内的独立部门运行。`deerflow.marketing.MarketingLoop` 只负责业务顺序：

1. 从 `BusinessContextAdapter` 读取业务基点；
2. 从 `AudienceAdapter` 读取目标受众；
3. 从 `TrendAdapter` 感知外部热点、素材或趋势；
4. 形成 `ContentOpportunity`；
5. 通过 `ContentGenerator` 产出草稿；
6. 通过 `ContentEvaluator` 评估；
7. 通过 `FeedbackStore` 记录反馈。

业务、受众、外部趋势、生成、评估和反馈都是可替换适配器。默认输入适配器让链路在没有网络和模型凭据时也能跑通；接入真实能力时只替换对应适配器，不改变闭环编排。

第六版 `ContentWorldView` 可以作为 `content_map` 传入。它只给机会附加 `content_root` 和 `editorial_promise` 提示，不是必需输入，也不会阻断运行。

Lead 原生工具名是 `run_marketing_loop`。后端单测运行方式：

```bash
cd backend
PYTHONPATH=packages/harness uv run pytest tests/test_marketing_loop.py -q
```


## Position and work semantics

当前 `MarketingLoop` 是 DeerFlow 原生营销岗位的能力接缝：它编排业务、受众、趋势、内容和反馈能力，但不承担 Lead 的身份判断、组织权限或用户意图解释。营销系统起号时，系统自身的主体事实必须来自服务端维护的产品资料；用户业务场景只使用用户文本中明确给出的事实，受众、预算、渠道和效果等未提供的信息保持未知。

下一层是 Work/Meaning 语义与持久化岗位方向。它会把“怎么起号”解释为一次 `account_start` 工作，并交付可检查的 `direction_proposal`；确认后再持久化岗位方向和后续产物谱系。这是同一个 Lead 的工作语义与持久状态，不是再造一个营销大脑，也不是给现有闭环增加固定入门阶段。
