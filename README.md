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
2. Create `.stou_texture_sync/m1a_config.json` under your home directory or set
   `STOU_TEXTURE_SYNC_CONFIG` to a configuration file. Use a unique preset name,
   an absolute directory with forward slashes and your Texture Set name.

   ```json
   {
     "preset": "<installed preset name>",
     "target_dir": "<absolute test directory>",
     "texture_sets": { "Coat": {} }
   }
   ```

   Enable the plug-in in Painter. Reload it after editing the file. If you see
   “未配置” (unconfigured), check the file location and contents.
3. Run **Full sync** to inspect the file count, images, dimensions and names. Import the
   files into a test UE project or check existing Texture source associations.
   Configure [directory monitoring](docs/adr/0002-route-a-auto-reimport.md#editor-settings).
4. Verify the materials before enabling real-time sync. Disable the plug-in
   before switching projects and check the next configuration.

The example uses a clothing Texture Set. For a body, set `"mode": "body_part"`
in its Texture Set entry and map each Tile number to a unique part name in
`tile_parts`. Output defaults to 1K. Use `"size_log2": 11` for a 2K Texture Set
or set individual overrides in `tile_size_log2`.

## Sync and recovery

- **实时同步** (Real-time sync) runs after drawing becomes idle. It defaults to off.
- **立即同步** (Immediate sync) processes pending changes and leaves the switch as it is.
- **完整同步** (Full sync) re-exports all enabled bindings and writes missing or different files.

“文件已发布” (File published) confirms a source file write. Check the entire
batch and the UE viewport separately. After partial publication, resolve the
write error or file lock, run Full sync and check every expected file before
resuming work. If the disk image is correct but UE still shows an older version,
check the source association and monitoring settings and reimport manually in
UE if necessary.

## Development

Clone this repository independently. Use Python 3.10 or newer and the
[checks for your change](AGENTS.md#verification). Run `python tools/package_sp.py`
at the repository root. Extract the `stou_texture_sync/` folder from the
test archive in `dist/` into
`<Documents>/Adobe/Adobe Substance 3D Painter/python/plugins/`.
Installation from the archive, reload and removal await verification.

[First release scope](https://github.com/Alexis-Li/StoUTextureSync/issues/3) ·
[Glossary](CONTEXT.md) · [Development and release](docs/workflow.md) · [GPL-3.0-only](LICENSE)
