# checkpoint-storage Specification

## Purpose

定义 LangGraph checkpoint 在 PostgreSQL 中的持久化行为：连接配置与归一化、启动期可用性验证、按 thread_id 的状态续接、checkpoint 数据库初始化、资源释放与保留策略，使研究任务的中间状态可靠落库且可被 SQL 审计。

## Requirements

### Requirement: Checkpoint 存储连接配置

系统 SHALL 从环境变量 `DATABASE_CHECK_POINT_URL` 读取 checkpoint 存储的 PostgreSQL 连接串；该变量未配置时 MUST 快速失败并在错误信息中指明变量名。连接串 SHALL 宽容接受 SQLAlchemy 方言前缀（如 `postgresql+asyncpg://`）并自动归一化为标准 PostgreSQL URI；百分号编码的密码（如 `%23`）SHALL 被正确解码。

#### Scenario: 方言前缀自动归一化

- **WHEN** `DATABASE_CHECK_POINT_URL` 配置为 `postgresql+asyncpg://user:pwd@host:5432/deepresearch_cp_v1`
- **THEN** 后端服务正常启动，checkpoint 读写全部成功

#### Scenario: 未配置即硬失败

- **WHEN** 进程环境与 `.env` 均未提供 `DATABASE_CHECK_POINT_URL`
- **THEN** 后端服务启动失败，错误信息包含 `DATABASE_CHECK_POINT_URL`

#### Scenario: 百分号编码密码

- **WHEN** 连接串密码字段为 `pgdr%23123`
- **THEN** 系统以解码后的密码 `pgdr#123` 成功连接数据库

### Requirement: 启动期初始化与失败语义

后端服务 SHALL 在启动阶段初始化 checkpoint 存储并幂等创建其数据表；初始化失败（数据库不可达、权限不足、建表失败）时服务 MUST NOT 开始监听端口。服务关闭时 SHALL 释放 checkpoint 存储的连接池。

#### Scenario: 数据库不可达时拒绝启动

- **WHEN** `DATABASE_CHECK_POINT_URL` 指向的 PostgreSQL 实例不可达
- **THEN** 启动过程以明确错误终止，服务不监听端口，而不是启动后在首个研究任务时才失败

#### Scenario: 正常启动后可提交研究

- **WHEN** checkpoint 数据库可达且服务启动成功
- **THEN** 研究任务提交与执行链路可用，checkpoint 写入该数据库

#### Scenario: 停止服务回收连接

- **WHEN** 后端服务被优雅停止
- **THEN** 其到 checkpoint 数据库的连接被关闭，不残留 idle 连接

### Requirement: 按 thread_id 续接与状态读回

研究任务状态 SHALL 以 thread_id（即 task_id）为键持久化；同一 thread_id 重复提交时 MUST 能从既有 checkpoint 续接执行（计划确认恢复、追问），且状态快照 SHALL 可读取用于 AI 消息标识对齐（保持 conversation-persistence 既有行为）。子图（subgraphs）状态 MUST 一并持久化。

#### Scenario: 计划确认后恢复执行

- **WHEN** 研究任务暂停在计划确认状态，用户确认后以同一 task_id 重新提交
- **THEN** 任务从既有 checkpoint 续接进入研究执行，不重新生成计划

#### Scenario: 状态快照消息标识对齐

- **WHEN** 研究任务完成后执行端读取该 thread_id 的状态快照
- **THEN** 可取到最后一条带标识的 AI 消息，其标识与业务库持久化的消息标识一致

#### Scenario: 跨进程重启恢复

- **WHEN** 后端服务重启后，客户端以重启前已暂停的 thread_id 重新提交
- **THEN** 任务仍能从重启前写入的 checkpoint 续接

### Requirement: Checkpoint 数据库初始化

初始化脚本 SHALL 幂等创建 checkpoint 数据库及其数据表：数据库已存在时 MUST 跳过且不报错。项目文档 SHALL 同时记录手工创建数据库的等价步骤。

#### Scenario: 首次初始化建库建表

- **WHEN** checkpoint 数据库尚不存在时运行初始化脚本
- **THEN** 数据库被创建，checkpoint 数据表建成，脚本正常结束

#### Scenario: 重复初始化为空操作

- **WHEN** checkpoint 数据库与数据表已存在时再次运行初始化脚本
- **THEN** 脚本跳过创建步骤并正常结束，已有数据不受影响

### Requirement: Checkpoint 长期保留

Checkpoint SHALL 长期保留，不设 TTL 自动过期；删除业务会话 MUST NOT 级联删除其 checkpoint。存储容量清理策略 SHALL 作为后续独立工作跟踪（issue 记录），不阻塞本能力上线。

#### Scenario: 超过原 TTL 周期仍可续接

- **WHEN** 研究任务完成 7 天后以同一 thread_id 重新提交
- **THEN** 任务仍能从 checkpoint 续接，状态不因时间流逝丢失
