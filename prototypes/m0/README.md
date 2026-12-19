# M0 host probes

These scripts exercise the prototype in [M0](https://github.com/Alexis-Li/StoUTextureSync/issues/2).
The `live` scenario runs `painter_live_loop.py` and `stou_m0/`. Test the
[product plug-in](../../plugins/stou_texture_sync/) itself for
[M1a acceptance](https://github.com/Alexis-Li/StoUTextureSync/issues/11).
The probes stay outside the Painter package.

## Measurements

[measurements.json](measurements.json) is a hand-made summary of the
2026-10-19 runs and 2026-10-21 focus retest. The raw logs were not retained.
The original bench predates the duplicate-notification correction in
`6288e96385ff1a343ed1dd44ba1643d82dfbb571`. Two series were corrected by
hand. The focus retest used `eafc3dd4024f362d94448b5a1e71196300578f96`.
See [DEC-01](../../docs/adr/0002-route-a-auto-reimport.md) for the chosen settings.

- Painter 11.0.0 and official Unreal Editor 5.7.4-51494982 ran together on
  Windows 11 Pro with 32 GB RAM and an RTX 4060. Tests used bundled meshes,
  scripted edits and nearly solid PNGs in an empty UE project.
- Median edit-to-last-reimport times were 3.03 s for one changed 1K file and
  3.94 s for three changed 1K files (five runs each). The latter exported
  twelve files and skipped nine unchanged ones. The twelve-file 1K and 2K
  series measured UE alone. No run measured viewport visibility.
- All 176 atomic reimports in the UE series matched the published file's MD5.
  The additional 21 live-loop reimports have no recorded MD5. Unchanged import
  settings, material references, no new assets and saved packages were log
  observations without retained per-trial counts.
- The offline probe rewrites identical source files to test UE detection.
  Product Full sync skips identical files. With startup detection disabled,
  the probe's forced rewrite recovered missed changes.
- Painter reported zero-based Tile coordinates. A planned Emissive map was
  absent without its channel. The four Tiles had identical content per map,
  so these runs cannot verify part mapping or channel layout. Project copies
  shared a UUID. The focus retest covered scripted edits only.
- The `export` probe recorded an empty file list for a missing Tile (`[[2, 1]]`).
  The original logs showed that an unknown Texture Set raised an error before
  writing. Painter messages were localized. Check status and file lists
  instead of matching message text.

## Reproducing

Run each block as a unit from the repository root in PowerShell 7.3 or
later. Painter and UE runs each create a fresh folder under `../.tmp/`.
Start with an empty Painter session. Scenarios close open projects and
clear their working folders. The UE bench replaces all PNGs in its source
directory and rewrites the test project's settings.

Replace the placeholders. The `body_udim` sample has Tiles 1001, 1002, 1011
and 1012. `clothing_2ts` has two Texture Sets. The private preset used for
the measurements is not bundled. Select an installed preset that exports
Albedo, ARM and Normal PNGs named like `T_$textureSet_Albedo(_$udim)`.

### Painter

Start Painter with `--enable-remote-scripting`. The scenario runner sends
commands through `painter_remote.py` and prints the resulting JSON lines.

```powershell
& {
  Set-StrictMode -Version 3
  $ErrorActionPreference = 'Stop'
  $runner = (Get-Item -LiteralPath 'prototypes/m0/run_painter_scenario.py').FullName
  $preset = @{ preset_name = '<installed preset name>' } | ConvertTo-Json -Compress
  $scratch = (New-Item -ItemType Directory -Path "../.tmp/stou-painter-$([guid]::NewGuid())").FullName
  Write-Host $scratch
  python $runner identity --scratch $scratch &&
  python $runner events --scratch $scratch --kw '{"throttle_ms":500}' --log-name events_500 &&
  python $runner export --scratch $scratch --kw $preset &&
  python $runner heavy --scratch $scratch --kw $preset || Write-Error 'Painter probe failed'
}
```

### Unreal Editor

The bench starts `ue_probe.py`, imports the twelve generated images into
`/Game/StoU` on first use and restarts the editor between configurations.

```powershell
& {
  Set-StrictMode -Version 3
  $ErrorActionPreference = 'Stop'
  $editor = (Get-Item -LiteralPath '<UE5.7>/Engine/Binaries/Win64/UnrealEditor.exe').FullName
  $bench = (Get-Item -LiteralPath 'prototypes/m0/ue_publish_bench.py').FullName
  $id = [guid]::NewGuid()
  $scratch = (New-Item -ItemType Directory -Path "../.tmp/stou-ue-$id").FullName
  Write-Host "Run ID $id" $scratch
  $options = @(
    '--ue-exe', $editor, '--uproject', "$scratch/ue_project/StoUProbe.uproject",
    '--source', "$scratch/ue_src", '--log', "$scratch/ue_probe.jsonl",
    '--commands', "$scratch/ue_cmd", '--out', "$scratch/bench.jsonl"
  )
  python prototypes/m0/ue_make_sources.py "$scratch/ue_src" &&
  python prototypes/m0/ue_make_project.py "$scratch/ue_project" "$scratch/ue_src" &&
  python $bench @options --plan default || Write-Error 'UE probe failed'
}
```

Use `--plan quick` for a short run or `--plan offline` for startup detection.
With Painter open, `--plan focus --reps 10` deliberately changes focus and
samples the foreground process every 50 ms. Run it on an idle machine.

### Live loop

Start Painter with remote scripting. In the UE block replace `--plan default`
with `--plan serve --focus-log "$scratch/focus.jsonl"`. Wait for `"ready": true`
and leave it running. In a second terminal run the following block and paste
the **Run ID** printed by that bench. It fills in the paths in
[the configuration template](example_live_config.json) for this run.

```powershell
& {
  Set-StrictMode -Version 3
  $ErrorActionPreference = 'Stop'
  $id = [guid]::Parse((Read-Host 'UE run ID'))
  $scratch = (Get-Item -LiteralPath "../.tmp/stou-ue-$id").FullName
  foreach ($path in $scratch, "$scratch/ue_src", "$scratch/ue_cmd") {
    $dir = Get-Item -LiteralPath $path
    if (!$dir.PSIsContainer -or $dir.LinkType) { throw 'Invalid UE run folder' }
  }
  $config = Get-Content -Raw -LiteralPath 'prototypes/m0/example_live_config.json' | ConvertFrom-Json
  $config.preset = '<installed preset name>'
  $config.target_dir = "$scratch/ue_src"
  $live = (New-Item -ItemType Directory -Path "$scratch/live").FullName
  $config.stage_dir = "$live/stage"
  $config.log = "$live/loop.jsonl"
  $config | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath "$live/config.json" -Encoding utf8
  $kw = @{ config = "$live/config.json" } | ConvertTo-Json -Compress
  try {
    python prototypes/m0/run_painter_scenario.py live --scratch $live --kw $kw ||
      Write-Error 'Live probe failed'
  } finally { New-Item -ItemType File -Path "$scratch/ue_cmd/stop_serve" }
}
```

The stop file ends the bench and closes its test editor. For a manual
prototype run in Painter, use `painter_live_loop.start("<config>")` and
`painter_live_loop.stop()`. Each batch is logged as one JSON line.
