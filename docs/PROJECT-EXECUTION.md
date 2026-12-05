# 项目执行、用量与经验

创建项目时选择主理 Bot、成员、协作方式和执行器偏好。Lean 默认关闭，
只在勾选且任务确实需要形式化时使用。已有项目仍使用 T1 默认配置。

| 方式 | 主理 Bot 如何组织工作 |
| --- | --- |
| T1 单负责人 | 持续负责目标，按需要交给原生执行器 |
| T2 负责人＋审核 | 形成候选，交独立任务审核，由负责人整合 |
| T3 团队协作 | 配置协作者，使用既有 delegate / Task / Dependency 分工 |
| T4 多路探索 | 有限探索，再比较真实产物并收敛 |
| T5 专项核查 | 固定候选及其引用，单独保存核查结果 |

这些是提供给主理 Bot 的组织偏好，不是固定阶段流水线，也不保证模型一定
委派。实际任务和回执才说明发生了什么。每次新 Task 使用新的原生会话，
通过现有 checkpoint、产物和任务事实续接；不声称已实现跨 Task 原生 resume。
负责／审核／探索执行器偏好始终服从用户已有的机器、执行器和权限硬约束。

## 预算与实际时间

- 项目时间从首次请求开始；后续消息和子 Work 共用同一期限。已有取消链
  在期限到达时停止工作；尚未确认停止的原生执行仍保留 UNKNOWN 和资源占用。
- Token 是软上限：在模型调用、任务派发及续跑边界检查已报告用量。并发、
  在途调用和未报告用量可能造成超额，不提供硬 Token 上限承诺。
- 探索／委派额度按整个项目累计，取消不返还；同时执行上限也包含 UNKNOWN。
- Planner、上下文压缩和原生执行器分别记录；累计快照去重，失败及取消也入账。
  缺失用量显示未确认，不当成免费调用。服务重启不会让旧 Planner 调用永远显示执行中。
- 工作详情展示已报告 Token、覆盖情况、执行器／用途／模型来源与最近 20 次执行。
  历时、排队和等待授权使用协调器时钟；原生运行时间来自设备回执。
  累计调用时间会把并行调用相加，不能当成项目总历时或 GPU 时间。
  未提供价格换算；adapter 名不代表底层模型。
- 本地入口路由调用在决定 Work 之前发生，单独记入服务路由用量，页面明确
  标示不归入项目预算。外部 Jev 服务没有提供的 provider 用量不属于本账本。

## Knowledge MCP 接口

本项目只登记、选择和连接外部 MCP 服务。知识库内容、检索、索引、托管及
知识服务的读写权限由单独项目实现。当前原生接线支持 Codex app-server 的
Streamable HTTP；其他执行器显式返回 `knowledge_executor_unsupported`。

1. 操作者先通过已有安装配置流程，在执行设备批准 `knowledge_bindings`，
   每项精确绑定 `url` 和 `bearer_token_env`。连接器同步 probe manifest 后，
   云端才能登记这项连接。仅存在一个凭据引用不代表批准新的用途。
2. 凭据值留在安装环境或既有 Vault；配置只填写环境变量名。安装配置会将
   该变量加入允许列表；所选凭据同时进入运行日志及回执的脱敏范围。
3. 使用操作者会话调用 `POST /api/v1/knowledge-connections`，请求示例：

```json
{
  "title": "项目文档",
  "url": "https://knowledge.example/mcp",
  "installation_ids": ["codex-local"],
  "bot_ids": ["bot-main"],
  "bearer_token_env": "PROJECT_KB_TOKEN",
  "enabled": true
}
```

对应安装批准项是
`{"url":"https://knowledge.example/mcp","bearer_token_env":"PROJECT_KB_TOKEN"}`。
需要 HTTPS，localhost 可使用 HTTP。URL 不接受内嵌凭据、query 或 fragment。
无鉴权的服务可省略 `bearer_token_env`。更新连接使用
`POST /api/v1/knowledge-connections/{id}`，带完整字段及当前 `revision`；
`enabled:false` 禁止新的派发。停用已经运行的查询须另走取消和服务端撤权。

4. 创建项目时从“协作者、知识与预算”选取连接。任务冻结连接版本，
   改地址、凭据引用或授权后，旧排队任务不得静默使用新连接。
5. 本机与连接器启动前都核对批准项；v5 启动合同绑定知识连接、期限和 Lean。
   旧设备须升级到支持 v5 才能运行这些任务；普通任务保持旧版本兼容。

知识连接经过原生 MCP 客户端，不把知识库全文或凭据写入 prompt。知识内容
仍是不可信数据。此检查不改变现有 L0 同用户信任模型，不是 OS 沙箱，
也不撤销原生 CLI 自带的其他 MCP 配置。

## 每次结果留下可追溯记录

每个已确认终态 Task 和已提交的用户回复都生成有界记录，引用原 Task、
execution 或 message 身份。UNKNOWN 仍是未确认执行，不伪造终态总结。
成功、失败及取消保持各自事实；失败日志不会变成可供模型读取的经验正文。

默认记录事实，语义防坑项标为“尚未归纳”；Bot 可以通过
`search_experience` 检索、`record_experience` 补充总结和防坑建议。
不强制增加模型调用。检索限于同 Bot、同项目，排除已被纠正或替代的回复；
Dreaming 产出不递归生成经验。经验建议不修改原始回执、业务结果或权限。

Lean 的可用性和版本由执行器回报。实际证明须保存工具链、源码、假设、
检查命令及输出；勾选、安装成功或 `--version` 成功都不等于证明通过。

只读聚合接口：`GET /api/v1/projects/{id}/execution` 和
`GET /api/v1/works/{id}/execution`；总结用 `offset` 翻页。
