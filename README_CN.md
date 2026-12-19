# StoUTextureSync

[English](README.md)

StoUTextureSync 将 Substance 3D Painter 导出的图片写到本地源贴图目录，
由 Unreal Editor 的 Auto Reimport 更新已有的 Texture。首次导入和材质连接由你完成。

## 当前可用性

**仅供隔离测试，尚无正式发布版。** `0.0.0` 已合入[最小同步功能](https://github.com/Alexis-Li/StoUTextureSync/pull/14)，
包括本地 JSON 配置、三个同步控件和状态显示。配置编辑、文件预览、多工程隔离和重开恢复仍待完成。

目标环境为 Windows、Painter 11.0 和官方 Unreal Editor 5.7.4。
[原型实验](prototypes/m0/README.md)使用合成样本。当前插件尚未完成[实机验收](https://github.com/Alexis-Li/StoUTextureSync/issues/11)，
从停笔到 UE 画面更新的五秒目标也待验证。

**请用工程副本和独立的测试目录。** 切换工程可能沿用原来的输出目录和实时开关。
普通命名可能改写文件前缀，缺图或坏图也可能被当作成功。请勿指向正式源贴图目录。

## 试用配置

1. 准备 Painter 测试工程、已安装的 PNG 导出预设和空的源贴图目录。
   按[开发说明](#开发)生成并解压测试包。
2. 在用户主目录下创建 `.stou_texture_sync/m1a_config.json`，也可用环境变量
   `STOU_TEXTURE_SYNC_CONFIG` 指定文件。按[最小示例](README.md#test-configuration)
   填写唯一的预设名、用 `/` 分隔的绝对目录和实际 Texture Set 名。
   在 Painter 里启用插件，修改配置后重新加载。若显示“未配置”，先核对文件位置和内容。
3. 先用**完整同步**核对图片数量、内容、尺寸和命名，再将图片导入测试用 UE 工程或核对已有 Texture 的源文件关联。
   按[目录监控设置](docs/adr/0002-route-a-auto-reimport.md#editor-settings)配置 UE。
4. 确认贴图与材质对应正确后再开启实时同步。切换工程前先停用插件并核对下一份配置。

示例按服装的 Texture Set 输出。裸模在对应项中设置 `"mode": "body_part"`，
用 `tile_parts` 将每个 Tile 编号映射到独立部位名。默认输出 1K，
可用 `"size_log2": 11` 将某个 Texture Set 设为 2K，或用 `tile_size_log2` 按部位指定。

## 同步与恢复

- **实时同步**在绘制停下后自动处理变化，配置中默认关闭。
- **立即同步**只处理已记录的待同步变化，保持实时开关状态。
- **完整同步**重新导出所有启用的绑定，只写入缺失或内容与磁盘不同的图片。

“文件已发布”只表示有源图片写入，仍需核对整批文件和 UE 画面。若提示部分发布，
先排除文件占用或写入错误，再执行完整同步，逐张核对后再继续绘制。
若磁盘图片正确而 UE 仍显示旧内容，请检查源文件关联和监控设置，必要时在 UE 中手动重新导入。

## 开发

可独立克隆本仓库。使用 Python 3.10 或更高版本，按[项目规则](AGENTS.md#verification)选择检查。
在仓库根目录运行 `python tools/package_sp.py`，将 `dist/` 下测试包中的
`stou_texture_sync/` 文件夹解压到 `<Documents>/Adobe/Adobe Substance 3D Painter/python/plugins/`。
从压缩包安装、重载和卸载仍待验证。

[首版范围](https://github.com/Alexis-Li/StoUTextureSync/issues/3) ·
[术语](CONTEXT.md) · [开发与发布](docs/workflow.md) · [GPL-3.0-only](LICENSE)
