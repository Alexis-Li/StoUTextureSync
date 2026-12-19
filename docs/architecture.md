# 同步架构

Painter 负责生成贴图，插件负责把正确的图片交给指定工程，UE 负责更新已有的
Texture 和视口。两端通过[本地源图](adr/0001-file-based-sync.md)衔接。
首次导入、材质连接和 UE 资产保存由使用者负责。

## 一次修改怎样到达画面

| 环节 | 负责的工作 | 出现问题时先查 |
| --- | --- | --- |
| Painter 事件与调度 | 主线程接收修改、合并部位，工程可编辑且空闲后串行导出。导出期间的新变化留给下一批。 | [宿主与工程切换](../plugins/stou_texture_sync/host_painter.py) · [调度](../plugins/stou_texture_sync/scheduler.py) |
| 预览与导出 | 绑定前可预览名称和尺寸。同步时核对工程身份和路径，检查所有启用绑定的最终文件名，再按本批范围调用 Painter 官方导出。 | [配置](../plugins/stou_texture_sync/config.py) · [清单](../plugins/stou_texture_sync/export_plan.py) · [命名](../plugins/stou_texture_sync/naming.py) |
| 校验与发布 | 核对导出结果，后台检查整批 PNG，再持有目标目录锁，逐张对照磁盘。缺失或内容不同才写同目录临时文件并原子替换。 | [批次处理](../plugins/stou_texture_sync/pipeline.py) · [图片校验](../plugins/stou_texture_sync/image_validation.py) · [文件发布](../plugins/stou_texture_sync/publish.py) |
| UE 重导入与显示 | UE 监控最终源图目录，按已有源文件关联更新资产。Painter 面板只掌握文件发布结果。 | [自动重导入决策](adr/0002-route-a-auto-reimport.md) · [目录监控](../README_CN.md#ue-目录监控) |

## 三个容易混淆的边界

**变化范围与写入数量。** 当前按 Texture Set 和 Tile 合并修改。同一部位只改颜色时，
Painter 仍导出该部位全部启用输出。若三张中只有一张与磁盘不同，只有这一张被替换。
判断成本时分别看导出、写入和重导入的张数。

**整批检查与逐张生效。** 暂存目录与 UE 监控目录分开。校验失败时目标不变。
切换工程或关闭实时同步可使旧的自动任务失效，已完成的替换无法撤销。
部分发布后暂停自动同步，按[恢复步骤](../README_CN.md#同步与恢复)处理。
完整同步也会跳过相同文件，不能借它强制 UE 刷新。

**文件、资产和画面。** [同步日志](../plugins/stou_texture_sync/sync_log.py)只记录到文件发布阶段。
[双宿主验证工具](../tools/host/README.md)按批次核对贴图版本和独立画面对照。
只有正确版本的整批画面可确认时，才能计算最终耗时。观测工具独立于交付插件。

## 后续设计边界

保留 Painter 官方预设、修改合并、工程隔离和文件发布。后续在现有清单上补齐一条
贴图从制作到使用的对应关系，供预览、同步和故障定位共用。

**Painter 工程与 Texture Set → Tile / 部位 → 预设输出 → 本地源图 → 预期 UE 工程与 Texture**

服装可直接按 Texture Set 对应，不要求配置部位。预期资产路径只表达绑定意图。
实际打开的工程、源文件关联和共用同一图片的资产需要在 UE 中核对。

若[两端验证](roadmap.md)支持增加 UE 执行端，图片仍通过本地文件传递。
Painter 提供本批实际写入的源图与版本，UE 核对工程、目标资产和版本后再处理，
按批次返回逐图结果。定向重导入与原生监听不能重复处理同一范围。
UE 离线时仍可发布源图，重连后核对最新版本，拒绝过期回执。
这些是候选设计。当前操作见[使用手册](../README_CN.md)，术语见[词汇表](../CONTEXT.md)。
