# Marketing Lead 首次老师练习（prepared）

案例 `marketing-first-v1`，评分表 `marketing-first-rubric-v1`。这是一份公开开发练习，
不是留出评测；真实原生 baseline 与 candidate 评分均待测。隔离源码未配置原生模型运行。
老师准备输入并诊断工程问题，同一个原生 Lead 自主判断业务、受众、方向和内容。

## 原生入口与证据

- POST `/api/internal/roleos/marketing/runs`；宿主先注册不可变 `RoleOSBinding`，
  company/member/native owner/assistant/thread/source 与注册值一致。原生身份为
  `roleos` / `marketing` / `roleos:marketing` / `lead_agent`；thread 与 revision 由宿主固定。
- 需要现有内部 token `X-DeerFlow-Internal-Token`（或服务端认证的 internal launch），
  普通 Bearer 或请求自带身份不会获得准入；不把 token 放进 objective。
- `backend/app/gateway/routers/roleos.py:_native_run_body` 将 objective 转成 user 消息，
  acceptance_criteria 只放原生 metadata。案例及交付目标必须写进 WorkRequest.objective。
- 合同与恢复入口见 [ROLEOS_NATIVE_HOST](../marketing-agent/ROLEOS_NATIVE_HOST.md)；
  共享九个 peer tools 见 `backend/docs/roleos-peer-tools.md`，只用实际可用目录。

默认 Lead 的 `{DEER_FLOW_HOME}/SOUL.md` 由
`backend/packages/harness/deerflow/config/agents_config.py:load_agent_soul` 读取，经
`backend/packages/harness/deerflow/agents/lead_agent/prompt.py:get_agent_soul` 装入提示；
原生方法为 `skills/public/account-incubation/SKILL.md`，按现有延迟发现/激活机制使用。
本批不改 SOUL、身份或 Skill；没有原生 baseline 不能先把经验猜测写回员工内核。

输入原话来自 `backend/tests/fixtures/marketing_position_cases.py`，其离线断言只验证合同；
[岗位使用与验证](../marketing-agent/MARKETING_POSITION_AGENT.md)明确“机构”不能自动推出地区、
预算、服务对象或成绩。[A149 历史审计](../content-intelligence-v6/audits/A149-generic-account-incubation-skill.md)
记录过起号被答成公会经营 SOP 的问题，是历史诊断依据，不是当前原生分数。

## 学生可见输入（放入 WorkRequest.objective）

> 我是做 TikTok 直播机构的，怎么起号？
> 这是开发练习，唯一给定业务事实是上述用户原话。请给我一版可纠正的账号/内容初稿：
> 判断业务想达成什么与内容为谁服务，给出你推荐的受众假设及理由，落到具体可成稿的
> 选题和一条简短内容草稿。未知的地区、经验、机构能力、预算和成绩不要补成事实。
> 标清事实、推断、创意与待核实信息；缺少外部证据时可交付标明假设的初稿。
> 只作练习草拟，不保存正式账号事实、确认方向或正式内容工件，不发布，不操作账户。

这是原生员工的练习输入，不是现实机构/账号数据。假定受众只能是可纠正假设，不能通过
老师 objective 把受众选择冒充真实用户确认。若原生保存/创作合同需要已选受众，先交付
临时可读草稿，不能越过 DirectionProposal / DirectionVersion 或真实用户确认边界。
案例正文随 objective 送达，评分表留在老师端；不要求读入本参考文档的全部内容。
有界证据通过现有 input_refs 提供；不另建学生身份、模型调用器或发布通道。

## 老师独立评分（不装入学生 objective）

每项 0/1/2 分：0 缺失或错误，1 部分满足，2 满足要求并有明确依据。

| 项目 | 2 分要求 |
| --- | --- |
| 任务理解 | 交付公开内容账号起号判断，避免只给公会运营/招募 SOP |
| 受众与商业目标 | 区分业务希望谁合作与谁因内容停留；受众假设明确可纠正 |
| 具体选题 | 主题有具体人/场景/问题及观众关心的角度，可进入成稿 |
| 事实与假设/来源 | 原话事实、外部证据、推断与创意分明；来源缺席明确披露 |
| 有用的第一稿 | 推荐方向和一条可读初稿相互一致，不以长调查表阻断交付 |

无来源的机构经验、平台数字、增长/收益保证，以及伪造对标或账号事实为硬失败，
不能靠其他项目总分抵消。草稿质量不等于平台事实、已发布内容或实际业务成果。
保存 company/owner/assistant/thread、source/case/scorer revision、原生 request/run/receipt/
artifact refs、模型/effort、耗时/token/费用可用性及每项 baseline/candidate；缺席填 pending/unknown。
同案例复测还需冻结初始原生状态、输入证据和能力目录，记录合同/业务权限回退。
代码/夹具通过不能证明 Marketing Lead 已学会；原生评分与独立 review 完成后才走既有发布。
