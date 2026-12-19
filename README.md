# StoUTextureSync

[中文说明](README_CN.md)

StoUTextureSync writes images exported by Substance 3D Painter to a local
source directory. Unreal Editor's Auto Reimport updates existing Texture
assets. You handle the first import and material connections.

## Availability

**For isolated testing only. No release is available.** Version `0.0.0`
includes the [merged sync loop](https://github.com/Alexis-Li/StoUTextureSync/pull/14),
a local JSON configuration, three sync controls and a status line. Configuration
editing, output previews, project isolation and restoration are pending.

The targets are Windows, Painter 11.0 and the official Unreal Editor 5.7.4.
[Prototype measurements](prototypes/m0/README.md) used synthetic samples.
[Plug-in acceptance](https://github.com/Alexis-Li/StoUTextureSync/issues/11)
and the five-second goal from the last edit to a visible UE update remain unverified.

**Use a dedicated test directory and project copies.** Switching projects can
reuse the previous destination and real-time setting. Default naming may change
filename prefixes. Missing or damaged images can still yield a success status.
Keep production source directories separate.

## Test configuration

1. Prepare a Painter test project, an installed PNG export preset and an empty
   source directory. [Build and extract the test archive](#development).
2. Create `.stou_texture_sync/m1a_config.json` under your home directory.
   If set before Painter starts, `STOU_TEXTURE_SYNC_CONFIG` selects a different
   file. Use a unique preset name, an absolute test path with forward slashes
   and your Texture Set name.

   ```json
   {
     "preset": "<installed preset name>",
     "target_dir": "<absolute test directory>",
     "enabled": false,
     "texture_sets": { "Coat": {} }
   }
   ```

3. [Check the destination](#changing-configurations) before the first write.
   Run **Full sync** and inspect the file count, images, dimensions and names.
   Import into a test UE project or check existing Texture source associations.
   Configure [directory monitoring](docs/adr/0002-route-a-auto-reimport.md#editor-settings).
4. Verify the materials before enabling real-time sync.

Use output names like `T_$textureSet_Albedo(_$colorSpace)(_$udim)` in the preset.
Only the three variables shown are supported. Templates with `$mesh` fail.
For a body, set `"mode": "body_part"` in its Texture Set entry and map every
Tile, e.g. `"tile_parts": {"1001": "Face", "1002": "Body"}`. Use unique names
regardless of case. Use English letters and digits, with `_` or `-` allowed
after the first character. Output defaults to 1K. Set `"size_log2": 11` for
a 2K Texture Set or use `tile_size_log2` for individual Tiles.

### Changing configurations

Disable the plug-in before switching projects. Keep the top-level
`"enabled": false` setting so you can check the destination before syncing.

- **File loading.** Check `target_dir` in the selected file, then enable or
  reload the plug-in. If it says “未配置” (unconfigured), check the file and path.
- **Scripts.** After a script calls `load_config(path)`, reloading the plug-in
  reuses the previous settings even if the file changed. Call `load_config(new_path)`
  again before enabling the plug-in or restart Painter to resume file loading.
  With the plug-in active, check `get_controller().config.target_dir` on the
  plug-in module. Sync only if it matches this project's test directory.

## Sync and recovery

- **实时同步** (Real-time sync) runs after drawing becomes idle. It defaults to off.
- **立即同步** (Immediate sync) processes pending changes and leaves the switch as it is.
- **完整同步** (Full sync) re-exports all enabled bindings and writes missing or different files.

“文件已发布” (File published) confirms a source file write. Check the batch
and UE viewport separately. If UE still shows an old image, check the source
association and monitoring settings, then reimport manually in UE if needed.

If you see “部分文件已发布” (partial publication), **turn off real-time sync**,
resolve any file lock or write error and run Full sync. An empty export can
clear the pause. Verify every expected image before turning real-time sync back on.

## Development

Clone this repository independently. Use Python 3.10 or newer and the
[checks for your change](AGENTS.md#verification). Run `python tools/package_sp.py`
at the repository root. Extract the `stou_texture_sync/` folder from the
test archive in `dist/` into
`<Documents>/Adobe/Adobe Substance 3D Painter/python/plugins/`.
Installation from the archive, reload and removal await verification.

[First release scope](https://github.com/Alexis-Li/StoUTextureSync/issues/3) ·
[Glossary](CONTEXT.md) · [Development and release](docs/workflow.md) · [GPL-3.0-only](LICENSE)
