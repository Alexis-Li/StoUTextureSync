# StoUTextureSync

[English](README.md)

StoUTextureSync 将 Substance 3D Painter 导出的图片写到本地源贴图目录，
由 Unreal Editor 的 Auto Reimport 更新已有的 Texture。首次导入和材质连接由你完成。

## 当前可用性

**`0.0.0` 仅供测试，请使用工程副本和独立的源贴图目录。** 目前尚无正式发布版。
适用于 Windows、Painter 11.0 和官方 Unreal Editor 5.7.4。当前用 JSON 配置，
面板提供三个同步控件和状态。大批量、2K 输出或 UE 在后台时，停笔到画面完整更新
可能超过五秒。手绘板连续落笔体验仍待[实机验收](https://github.com/Alexis-Li/StoUTextureSync/issues/11)。

[开发路线](docs/roadmap.md) · [同步架构](docs/architecture.md) ·
[产品需求](https://github.com/Alexis-Li/StoUTextureSync/issues/1) · [首版验收](https://github.com/Alexis-Li/StoUTextureSync/issues/3)

## 试用配置

1. 按[开发说明](#开发)生成并解压测试包。将 Painter 工程副本保存为 `.spp`，
   准备已安装的 PNG 导出预设和空的测试目录。
2. 在用户主目录下创建 `.stou_texture_sync/m1a_config.json`。若在启动 Painter 前设置了
   `STOU_TEXTURE_SYNC_CONFIG`，插件优先读取它指定的文件。按[最小示例](README.md#test-configuration)
   填写唯一的预设名、用 `/` 分隔的绝对目录和实际 Texture Set 名。
3. 启用插件。若面板提示文件错误，请修正后重载。
   在 Painter 的 Python 控制台运行以下命令，核对配置文件、输出目录、预计文件名和尺寸。

   ```python
   import stou_texture_sync
   controller = stou_texture_sync.get_controller()
   print(controller.config_path, controller.config.target_dir)
   print([(item.final_name, item.size) for item in controller.preview().values()])
   ```

4. 确认工程和路径无误后，执行一次 `stou_texture_sync.bind_current_project()`。
   插件将工程标识和 `.spp` 路径写回 JSON，两者都匹配时才允许同步。
5. 执行**完整同步**，对照预览检查图片。将图片导入测试用 UE 工程，或核对已有 Texture 的源文件关联。
   配置[目录监控](#ue-目录监控)，确认材质显示正确后再开启实时同步。

### UE 目录监控

在 UE 的 Auto Reimport 设置中开启 **Monitor Content Directories**。添加最终源图目录的
绝对路径，指定挂载点，包含 `*.png`。暂存目录放在监控范围外。
关闭 **Auto Create Assets**、**Auto Delete Assets** 和 **Prompt Before Action**。
需要在 UE 关闭期间绘制时，开启 **Detect Changes On Startup**。

**Import Threshold Time** 建议先用 1 秒。若源图目录独立、文件均写完后一次替换，
可试 0.3 秒。这个设置也影响其他监控目录，若有软件直接写入大文件，UE 可能过早读取。
建议保留后台节流以减少绘制时的资源占用。插件不会修改 UE 设置。

### 切换配置

切换工程或**另存为**后，选择对应的 JSON，或新建一份配置，指定独立目录后绑定。
编辑文件后重载插件。用 `stou_texture_sync.load_config(path)` 指定文件后，插件只记住路径，
每次重载都会重读该文件，直到另选文件或重启 Painter。换配置后按第 3 步重新核对。

日志默认写入暂存目录的 `sync_log_v2.jsonl`。如需指定 `log_path`，请在 `target_dir` 之外
新建独立的 `.jsonl` 日志，或沿用已有的 StoUTextureSync v2 日志。插件拒绝向旧版日志、链接和资产文件追加内容。

### 输出规则

- 预设模板可用 `T_$textureSet_Albedo(_$colorSpace)(_$udim)`，只支持示例中的三个变量。
  默认保留前缀、去掉 Tile 尾号。若因此重名，可设 `"strip_tile_suffix": false` 保留尾号。
- 裸模在对应 Texture Set 下设置 `"mode": "body_part"`，为每个 Tile 指定部位，
  例如 `"tile_parts": {"1001": "Face", "1002": "Body"}`。部位名忽略大小写后不能重名，
  只用英文字母和数字，首字符之后还可用 `_` 或 `-`。
- 使用 8 位或 16 位非隔行 PNG，支持灰度、带透明通道的灰度、RGB 和 RGBA。
  写入前会校验图片完整性和尺寸。长边默认 1K，最高 2K。用 `"size_log2": 11` 将整个 Texture Set
  设为 2K，或用 `tile_size_log2` 按 Tile 指定。
- 只有纯自发光（Emissive）图或纯烘焙 ID 图在确认缺少对应输入时才允许缺省。
  插件按预设中的通道连接判断，文件名含 `ARM` 也不会自动跳过。

## 同步与恢复

- **实时同步**在绘制停下后自动处理变化。保存备份时保留开关，重开工程或重载插件后需手动开启。
- **立即同步**只处理已记录的待同步变化，保持实时开关状态。
- **完整同步**重新导出所有启用的绑定，只写入缺失或内容与磁盘不同的图片。

失败后若仍保留待处理的变化，按面板提示用**立即同步**重试。关闭实时同步会清空原待处理范围，
此时需用**完整同步**恢复。部分文件已发布或发布中断后，先**关闭实时同步**，排除写入错误，再执行**完整同步**。
空导出无法解除暂停。确认整批图片正确后再开启实时同步。插件不会自动删除旧的源图片。

实时同步默认将 Painter 的贴图事件间隔设为 500 毫秒，收到最后一次修改事件后再等 1 秒。
“文件已发布”只表示有源图片写入。后台节流可能让视口在重新导入后仍显示旧内容。
请切回 UE 核对画面。若磁盘图片正确而 UE 漏掉更新，检查源文件关联和监控设置，
再手动重新导入。完整同步会跳过内容相同的文件。

## 开发

可独立克隆本仓库。使用 Python 3.10 或更高版本，按[项目规则](AGENTS.md#verification)选择检查。
在仓库根目录运行 `python tools/package_sp.py`，将 `dist/` 下测试包中的
`stou_texture_sync/` 文件夹解压到 `<Documents>/Adobe/Adobe Substance 3D Painter/python/plugins/`。

[术语](CONTEXT.md) · [双宿主验证](tools/host/README.md) · [原型实验](prototypes/m0/README.md) ·
[开发与发布](docs/workflow.md) · [GPL-3.0-only](LICENSE)
