# Spec Delta

## MODIFIED Requirements

### Requirement: 会话删除
系统 SHALL 允许用户删除本人会话，其消息 MUST 级联删除；对进行中（running）会话的删除 SHALL 被允许，执行端后续落库优雅降级；删除会话 MUST NOT 删除其对话检查点（checkpoint 长期保留，清理策略见 `checkpoint-storage` 能力）。

#### Scenario: 删除本人会话
- **WHEN** 用户删除本人会话
- **THEN** 会话与其全部消息被删除，返回成功；列表刷新后不再出现

#### Scenario: 删除他人会话
- **WHEN** 用户尝试删除他人或不存在的会话
- **THEN** 返回 404

#### Scenario: 删除进行中的会话
- **WHEN** 删除一个仍在执行的会话
- **THEN** 删除立即生效；任务完成时执行端落库跳过（仅告警），进行中的事件流直播不受影响
