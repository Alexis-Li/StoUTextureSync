# StoUTextureSync terminology

| Term | Meaning |
| --- | --- |
| Source image · 源贴图 | The final local image used as an existing UE Texture's import source. |
| Texture binding · 贴图绑定 | One Painter output, its source-image path and the expected UE Texture in one project. |
| Body part mapping · 部位映射 | A Painter UV Tile maps to a named body part in an ordinary source image. UE uses separate Textures. |
| Real-time sync · 实时同步 | Automatically process changes after drawing becomes idle, at the configured export quality. |
| Immediate sync · 立即同步 | Process pending changes in enabled bindings without changing the real-time switch. |
| Full sync · 完整同步 | Re-export every enabled binding. Publish missing files and files whose content differs from disk. |
| Sync batch · 同步批次 | One request's outputs for a project and scheduling generation. Each file is replaced individually. |
| File published · 文件已发布 | A source file has been replaced. UE import and viewport display are separate observations. |
| Partial publication · 部分发布 | Some replacements succeeded and others failed. Automatic sync pauses. Verify the batch after [Full sync](README.md#sync-and-recovery) before resuming. |
| Reimport · 重导入 | UE reads a source revision into an existing Texture. Verify each changed asset against the corresponding file. |
| Viewport update · 画面更新 | The UE viewport shows the expected revision of every changed map in the batch. This is the endpoint for [sync timing](tools/host/README.md#分段计时). |
