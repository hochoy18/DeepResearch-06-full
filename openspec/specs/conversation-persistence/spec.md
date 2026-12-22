# conversation-persistence Specification

## Purpose

将用户的研究会话与对话消息可靠持久化到 PostgreSQL：覆盖会话创建与归属、用户消息幂等落库、执行端 AI/Plan 消息落库、会话状态流转与数据库故障降级，为跨刷新的会话恢复和历史回看提供数据基础。

## Requirements

### Requirement: 会话创建与归属
系统 SHALL 在研究任务提交成功后创建会话记录，归属提交用户及其所属租户；标题取首条用户消息内容截断至 256 字符。

#### Scenario: 首次提交创建会话
- **WHEN** 用户首次提交研究任务且任务入队成功
- **THEN** 创建会话记录，状态为 running，标题为首条 human 消息截断 256 字符，携带用户与租户标识

#### Scenario: 复用会话不重建
- **WHEN** 以同一会话标识再次提交（Plan 确认或追问）
- **THEN** 不重复创建会话、不修改标题，状态更新回 running，更新时间前移

### Requirement: 用户消息幂等落库
系统 SHALL 在任务提交时持久化用户（human）消息；前端全量回传历史时 MUST NOT 重复落库，以会话内客户端消息标识判重。AI 消息一律不由提交入口落库。

#### Scenario: 只落新消息
- **WHEN** 提交的请求体包含已落库的历史消息与新消息
- **THEN** 仅未落库的 human 消息被新增，会话内序号（seq）连续递增

#### Scenario: 请求重放幂等
- **WHEN** 完全相同的提交请求被重放（重试/双击）
- **THEN** 不产生任何新的消息行

#### Scenario: AI 消息被提交入口忽略
- **WHEN** 请求体中包含 type 为 ai 的消息（如 plan 气泡、历史报告）
- **THEN** 提交入口不将其落库

#### Scenario: 无客户端标识的消息
- **WHEN** human 消息缺少客户端标识
- **THEN** 仍正常落库，且不参与判重

### Requirement: AI 最终消息落库与标识对齐
系统 SHALL 在研究正常完成时由任务执行端持久化最终 AI 报告，消息标识 SHALL 与对话检查点（checkpoint）内的消息 id 对齐，无法获取时降级为服务端生成的唯一标识；完成事件 SHALL 携带该标识与元数据（来源列表、模型、耗时）。

#### Scenario: 完成时落库
- **WHEN** 研究任务正常产出最终报告
- **THEN** 落库一条 ai 消息，元数据含来源列表、模型、耗时与来源数，会话状态置为 completed；先落库、后推送完成事件

#### Scenario: 追问时上下文不重复
- **WHEN** 前端携带已落库的 AI 消息（含对齐后的标识）再次提交追问
- **THEN** 对话检查点按消息 id 去重，最终报告不在模型上下文中重复累积

#### Scenario: 检查点标识获取失败
- **WHEN** 无法从检查点取得消息 id
- **THEN** 使用服务端生成的唯一标识落库，流程不中断

### Requirement: Plan 消息持久化
系统 SHALL 在研究暂停等待 Plan 确认时，将计划内容作为一条 AI 消息持久化（元数据标记为 plan 类型），保证用户刷新或重新加载会话后仍能基于计划内容发起确认。

#### Scenario: 暂停时落库 plan
- **WHEN** 任务执行停在 Plan 确认点
- **THEN** plan 内容以 ai 消息落库、元数据标记 plan 类型，会话状态置为 paused

#### Scenario: 重载后确认不断链
- **WHEN** 用户重新加载该 paused 会话并提交「需求确认」
- **THEN** 系统能以加载到的 plan 内容与原会话标识继续研究流程

### Requirement: 会话状态机
会话 SHALL 维护 running / paused / completed / failed 四种状态：提交置 running，暂停待确认置 paused，正常完成置 completed，执行出错置 failed。

#### Scenario: 执行失败标记
- **WHEN** 任务执行过程中发生异常
- **THEN** 会话状态置为 failed，已落库的 human 消息保留

#### Scenario: 失败后重新提问
- **WHEN** 用户在 failed 会话中再次提交
- **THEN** 会话状态回到 running，新消息正常追加

### Requirement: 数据库故障降级
持久化失败 MUST NOT 阻断研究链路：提交时写库失败仍返回任务受理结果；完成时落库失败仍推送完成事件；所有失败仅记录告警日志。

#### Scenario: 数据库不可用时提交
- **WHEN** 数据库不可用，用户提交研究任务
- **THEN** 接口仍返回成功（含任务标识与流地址），仅记录 warning 日志

#### Scenario: 落库失败时事件照发
- **WHEN** 最终报告落库失败
- **THEN** 完成事件仍照常推送（可缺消息标识与元数据），前端降级为本地生成标识

### Requirement: 租户与用户模型（MVP）
系统 SHALL 维护租户（tenants）表，用户 SHALL 归属唯一租户；数据库初始化 SHALL 种子一个默认租户，种子用户归属它。会话记录 SHALL 冗余携带租户标识。本期业务查询按用户过滤，不做租户级隔离。

#### Scenario: 初始化种子
- **WHEN** 执行数据库初始化
- **THEN** 默认租户存在，种子用户（zhangsan/lisi）均归属默认租户

#### Scenario: 会话携带租户标识
- **WHEN** 创建会话记录
- **THEN** 会话携带所属用户的租户标识
