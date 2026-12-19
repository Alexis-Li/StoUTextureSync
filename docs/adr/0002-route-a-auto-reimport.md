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
The [plug-in measurements](../../tools/host/README.md) also found an import
notification without a visible update. Keep route A for file delivery and
existing assets. Reconsider a UE component (route B) if automatic recovery or
confirmed background refresh becomes essential. A notification alone cannot
establish that the viewport is current.

## Editor settings

- Enable **Monitor Content Directories**. Add the absolute source directory
  with a mount point and include `*.png`. UE rejected an unmapped absolute path.
- Disable **Auto Create Assets**, **Auto Delete Assets** and **Prompt Before Action**.
- Enable **Detect Changes On Startup** for edits made while UE is closed.
  Otherwise check the source association and reimport missed changes in UE.
- Start with **Import Threshold Time** at 1.0 s. Try 0.3 s to reduce latency
  in a directory of atomically replaced sources. This also affects other
  imports, where a writer might still be updating a file.
- Keep background CPU throttling for lower idle load. If the viewport lags,
  bring UE to the foreground. Disabling throttling increased CPU use in the
  test editor. A session-only frame cap reduced this cost but did not ensure
  a five-second update. The plug-in leaves editor settings alone.

Start Painter at 1K output, a 1.0 s idle wait and 500 ms `TextureStateEvent`
throttling during real-time sync. The throttle is global. Restore the previous
value when real-time sync stops or the plug-in closes, unless another tool
has changed it. A 0.65 s wait did not consistently meet five seconds for
12 changed maps. Keep output quality and scope independent of timing.
