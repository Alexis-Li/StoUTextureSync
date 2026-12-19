# StoUTextureSync

[中文说明](README_CN.md)

StoUTextureSync writes images exported by Substance 3D Painter to a local
source directory. Unreal Editor's Auto Reimport updates existing Texture
assets. You handle the first import and material connections.

## Availability

**Test build `0.0.0` only. Use project copies and a separate source directory.**
There is no release yet. This build targets Windows, Painter 11.0 and the
official Unreal Editor 5.7.4. Configure it in JSON. The panel has three sync
controls and a status display. Large batches, 2K output and background UE
viewports can take more than five seconds to update after the last stroke.
[Pen tablet acceptance](https://github.com/Alexis-Li/StoUTextureSync/issues/11) is pending.

[Roadmap](docs/roadmap.md) · [Sync architecture](docs/architecture.md) ·
[Requirements](https://github.com/Alexis-Li/StoUTextureSync/issues/1) · [First release acceptance](https://github.com/Alexis-Li/StoUTextureSync/issues/3)

## Test configuration

1. [Build and extract the test archive](#development). Save a Painter project
   copy as an `.spp` file. Prepare an installed PNG preset and an empty test directory.
2. Create `.stou_texture_sync/m1a_config.json` under your home directory.
   If set before Painter starts, `STOU_TEXTURE_SYNC_CONFIG` selects a different
   file. Use a unique preset name, an absolute test path with forward slashes
   and your Texture Set name.

   ```json
   {
     "preset": "<installed preset name>",
     "target_dir": "<absolute test directory>",
     "texture_sets": { "Coat": {} }
   }
   ```

3. Enable the plug-in. If the panel reports a file error, fix it and reload.
   In Painter's Python console, check the JSON path, destination and planned
   output names and sizes before binding.

   ```python
   import stou_texture_sync
   controller = stou_texture_sync.get_controller()
   print(controller.config_path, controller.config.target_dir)
   print([(item.final_name, item.size) for item in controller.preview().values()])
   ```

4. Confirm the project and paths, then run `stou_texture_sync.bind_current_project()`
   once. This saves the project ID and `.spp` path in the JSON. Both must match to sync.
5. Run **Full sync** and check the images against the preview. Import them
   into a test UE project or check existing Texture source associations.
   Set up [directory monitoring](#ue-directory-monitoring)
   and verify the materials before enabling real-time sync.

### UE directory monitoring

In UE Auto Reimport settings, enable **Monitor Content Directories**. Add
the absolute path to the final source directory with a mount point and
include `*.png`. Keep staging outside monitored paths. Disable **Auto Create Assets**,
**Auto Delete Assets** and **Prompt Before Action**. Enable **Detect Changes On Startup**
if you paint while UE is closed.

Start with **Import Threshold Time** at 1 s. Try 0.3 s for a dedicated source
directory where writers replace only complete files. This also affects other
monitored directories. UE may read a large file while another tool is still
writing it in place. Keep background throttling on to reduce resource use
while painting. The plug-in leaves UE settings alone.

### Changing configurations

For another project or a **Save As** copy, select its own JSON or create a
fresh one with a separate destination and bind it. Reload after editing.
`stou_texture_sync.load_config(path)` selects a file explicitly. Reloads
reread that path until you select another file or restart Painter. Repeat
step 3 after changing configurations.

The log defaults to `sync_log_v2.jsonl` in the staging directory. Keep any custom
`log_path` outside `target_dir`. Use a new, dedicated `.jsonl` file or an existing
StoUTextureSync v2 log. The writer rejects older logs, links and asset files.

### Output rules

- Use a preset template like `T_$textureSet_Albedo(_$colorSpace)(_$udim)`.
  Only these three variables are supported. The default keeps the prefix and
  strips the Tile suffix. Set `"strip_tile_suffix": false` to keep Tile numbers
  when names would collide.
- For a body, set `"mode": "body_part"` in the Texture Set and map every Tile,
  e.g. `"tile_parts": {"1001": "Face", "1002": "Body"}`. Names must be unique
  ignoring case. Use English letters and digits. After the first character,
  `_` and `-` are also allowed.
- Use non-interlaced 8- or 16-bit PNGs in grayscale, grayscale with alpha, RGB
  or RGBA. The plug-in checks image integrity and dimensions before writing.
  The long edge defaults to 1K and tops out at 2K. Use `"size_log2": 11` for
  a 2K Texture Set or `tile_size_log2` for individual Tiles.
- Painter may omit a listed output only when its sole input is a missing
  Emissive channel or a missing baked ID map. The preset's input connections
  determine this. A name like `ARM` grants no exception.

## Sync and recovery

- **实时同步** (Real-time sync) runs after drawing becomes idle. Saving a backup
  keeps it on. Turn it on manually after reopening a project or reloading the plug-in.
- **立即同步** (Immediate sync) processes pending changes and leaves the switch as it is.
- **完整同步** (Full sync) re-exports all enabled bindings and writes missing or different files.

Retry a failed batch with **Immediate sync** when the panel offers it.
Switching off real-time sync clears pending edits, so recovery then requires **Full sync**.
After a partial or interrupted publication, **turn off real-time sync**, fix
any write error and run **Full sync**. An empty export cannot clear the pause.
Check the batch before resuming. The plug-in never deletes obsolete source images.

By default, Real-time sync sets the Painter texture event interval to 500 ms
and waits 1 s after the last change event. “文件已发布” (File published)
confirms a source file write. Switch back to UE
to check the viewport. Background throttling can delay a visible update even
after reimport. If the source is correct but UE missed the change, check the
association and monitoring settings and reimport manually. Full sync skips
unchanged files.

## Development

Clone this repository independently. Use Python 3.10 or newer and the
[checks for your change](AGENTS.md#verification). Run `python tools/package_sp.py`
at the repository root. Extract the `stou_texture_sync/` folder from the
test archive in `dist/` into
`<Documents>/Adobe/Adobe Substance 3D Painter/python/plugins/`.

[Glossary](CONTEXT.md) · [Host checks](tools/host/README.md) · [Prototype experiments](prototypes/m0/README.md) ·
[Development and release](docs/workflow.md) · [GPL-3.0-only](LICENSE)
