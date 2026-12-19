# Changelog

## Unreleased

### Upgrade notes

- Save the Painter project, check the destination and [bind the JSON once](README.md#test-configuration)
  with `stou_texture_sync.bind_current_project()`. Use a separate JSON for each
  project or Save As copy. Re-enable Real-time sync after reopening or reloading. (#11)
- Remove any old `log_path` or `log` override to use `sync_log_v2.jsonl`, or
  choose a dedicated new `.jsonl` file outside the source directory. (#11)

### Added

- Control Real-time sync, Immediate sync and Full sync from the Painter panel.
  Configure Texture Sets, Tile mappings and a test source directory in a local
  JSON file. The panel reports file publication. (#11)
- Preview output names and dimensions in Painter's Python console before writing. (#11)
- Build a Painter installation archive and manage the product version with
  the [release commands](docs/workflow.md#release). (#3)

### Changed

- Sync logs use session-specific identifiers for Texture Sets and files. (#11)

### Fixed

- Block writes from a different project, preserve the switch when saving a
  backup and reread the selected configuration on reload. Preserve preset
  prefixes in default naming mode. (#11)
- Reject empty batches, missing required outputs and damaged or incorrectly
  sized PNGs before replacing source images. Require Full sync to recover
  from partial or interrupted publication. (#11)
- Count only complete batches with verified reimport and viewport evidence
  toward the five-second target. (#11)
