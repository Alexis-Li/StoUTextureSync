# DEC-01 · Use UE Auto Reimport

[Decision in M0](https://github.com/Alexis-Li/StoUTextureSync/issues/2#issuecomment-6263762679)
for Painter 11.0 and the official Unreal Editor 5.7.4.

Use [source images](0001-file-based-sync.md) and UE Auto Reimport (route A).
Write a complete temporary file beside each target and replace it atomically.
The [M0 probes](../../prototypes/m0/README.md#measurements) observed complete
imports and preserved material references on synthetic samples. This lets M1
ship without a separate UE component.

The panel reports file publication. UE source associations, import results
and viewport changes require separate verification. Full sync compares against
the disk file, so it cannot force UE to reimport an unchanged source.
Revisit directed reimport with a UE component (route B) if production evidence
shows a blocker in background refresh, recovery or confirmation of results.

## Editor settings

- Enable **Monitor Content Directories**. Add the absolute source directory
  with a mount point and include `*.png`. UE rejected an unmapped absolute path.
- Disable **Auto Create Assets**, **Auto Delete Assets** and **Prompt Before Action**.
- Enable **Detect Changes On Startup** for edits made while UE is closed.
- Start with **Import Threshold Time** at 1.0 s. The M0 runs found no reason
  to change background CPU throttling.

Start Painter at 1K output, a 1.0 s idle wait and 500 ms `TextureStateEvent`
throttling during real-time sync. The throttle is global. Restore the previous
value when real-time sync stops or the plug-in closes.
