# StoUTextureSync development rules

Work from this independent repository. Run Git and `gh` here. Keep builds,
tests and packaging independent of the collection, which owns only the
submodule registration and pin. Leave sibling projects untouched.

## Start or resume

Read this worktree's `HANDOFF.md` first if present. Check `git status -sb`,
recent commits and the relevant issue and PR before acting on it. Follow the
latest user instructions. Resume only work still in scope.

Keep the [local handoff](docs/workflow.md#session-handoff) current at
checkpoints and before long runs. Read other material as needed.

- Product and priorities · [manual](README_CN.md), [requirements #1](https://github.com/Alexis-Li/StoUTextureSync/issues/1), [roadmap](docs/roadmap.md).
- Sync behavior and boundaries · [glossary](CONTEXT.md), [architecture](docs/architecture.md) and relevant [decisions](docs/adr/).
- Performance and host evidence · [measurements and reproduction](tools/host/README.md).
- Design, independent review, tracking and release · [workflow](docs/workflow.md).

## Painter and asset safety

- Keep the plug-in in `plugins/stou_texture_sync/`, using lowercase snake_case
  modules, Painter 11.0's Python and PySide6. Keep tools and tests outside it.
  Add `modules/` or `startup/` only when used.
- Call Painter APIs on the main thread. Event callbacks record changes and
  schedule work. Workers may handle files. `close_plugin()` must undo
  `start_plugin()` registrations, stop timers and workers, restore global
  settings and remove UI so reloads are safe.
- Keep configuration, scheduling, naming and publication testable without
  Painter. Use its supported export API. Check project identity, current
  task, output paths, formats and completeness before publishing.
- Write only to configured or plug-in-owned paths. Never delete user source
  images. Change projects only as documented. Use a plug-in-owned metadata key.
- Keep scratch in `.tmp/` beside the Git root, falling back to the ignored
  `.tmp/` inside it. Clean only verified task-owned files. Keep caches, builds,
  archives, private assets, `.spp` projects and proprietary presets out of Git.
  Omit credentials and local paths from shared evidence. Preserve the GPL
  license and check third-party reuse separately.

## Verification

Run affected checks from the repository root, starting with the smallest
reproduction. Run shared checks once. Keep regression coverage for paths
that could overwrite source images or damage projects or assets.

| Scope | Commands |
| --- | --- |
| Documentation, rules or project files | `python tools/validate_project.py` |
| Painter runtime | `python tools/validate_project.py`, `python -m compileall -q plugins`, `python -m unittest discover -s tests` |
| M0 prototype logic | `python -m unittest discover -s prototypes/m0/tests` |
| Tools, versions, packaging, CI or layout | `python tools/validate_project.py`, `python -m unittest discover -s tests` |

Build the [archive](docs/workflow.md#release) when packaging is affected.
Ordinary Python checks cannot establish [host acceptance](docs/workflow.md#host-acceptance).
