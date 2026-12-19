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
The [plug-in measurements](https://github.com/Alexis-Li/StoUTextureSync/issues/11#issuecomment-7152653778)
include an import notification without a visible update. Only a viewport
comparison establishes the visual result. Keep route A as the delivery baseline.
The [UE comparison](https://github.com/Alexis-Li/StoUTextureSync/issues/19)
isolates viewport refresh from import scheduling on the same assets. Evaluate
the smallest intervention that meets acceptance before committing to a UE
component (route B). See the [roadmap](../roadmap.md) for adoption criteria.

## Editor settings

See the [English](../../README.md#ue-directory-monitoring) or
[Chinese](../../README_CN.md#ue-目录监控) setup instructions. UE rejected an
absolute path without a mount point. A 0.3 s import threshold reduced delay
in the test directory but also affects unrelated monitored paths. Keep 1 s
as the starting point and let users choose. Disabling background throttling
raised idle CPU use. A session-only frame cap reduced this cost without
ensuring a five-second update. The plug-in leaves editor settings alone.

Start Painter at 1K output, a 1.0 s idle wait and 500 ms `TextureStateEvent`
throttling during real-time sync. The throttle is global. Restore the previous
value when real-time sync stops or the plug-in closes, unless another tool
has changed it. A 0.65 s wait did not consistently meet five seconds for
12 changed maps. Keep output quality and scope independent of timing.
