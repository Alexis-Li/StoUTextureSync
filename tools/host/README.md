# 双宿主复现 · [#11](https://github.com/Alexis-Li/StoUTextureSync/issues/11)

## 重算已采集的结果

从仓库根目录运行下列命令。汇总把完整同步单列，按样本分组。比较不同设置时，按下表的样本和批次筛选同步记录，再用 `session` 和 `batch` 配对观测。没有独立画面对照的批次不计入五秒结果。

```powershell
python tools/summarize_sync_logs.py --sync-log tools/host/measurements/sync.jsonl --ue-log tools/host/measurements/observations.jsonl --strict-sanitize --markdown
```

均为 0.0.0 测试包，使用同一验收预设、500 ms 事件间隔。样本编号标识测试条件。见[分组结果](https://github.com/Alexis-Li/StoUTextureSync/issues/11#issuecomment-7152653778)和[开发路线](../../docs/roadmap.md)。

| 样本 | 同步批次及条件 |
| --- | --- |
| s001、s002、s008 | 服装 10 个纹理集、裸模 14 个纹理集 18 个 Tile。前两组 1K，s008 混合 1K 与 2K。包括占用、恢复与取消，单独核对文件。 |
| s003 | 裸模 1K 变化 12 张，等待 1 s。批次 6–8、9–11、12–14、15–17 依次为 UE 等待 1、0.3、0.3、1 s，前两组开后台节流，后两组关。 |
| s004、s005 | 关闭后台节流，UE 等待 0.3 s，Painter 等待 0.65 s。s004 的 2–4 为 1K 变化 12 张。s005 的 2–5、8–11、12–15 为 2K 变化 12、1、3 张。 |
| s006、s007 | 同上，1K。s006 的 2–5、6–9、11 变化 1、3、3 张，15–17 为限 30 帧变化 3 张。s007 的 7–10 为限 30 帧变化 12 张。s006 的 12–14 和 s007 的 2–4 是两次离线更新。 |
| s009、s010 | 1K 变化 12 张，关闭后台节流，限 30 帧，UE 等待 0.3 s。Painter 分别等待 1、0.65 s。每组最后一批和 s006 的 11、s007 的 10 都是连续改动 21 次。 |
| s011、s012 | 服装单纹理集，备份后延长工程锁、替换时关闭再开启、硬链接锁和旧日志冲突。故意阻止日志写入的批次（s011 的 7、s012 的 5）无记录，按面板和文件检查，排除计时。 |

| 样本 | 实测包 SHA-256 |
| --- | --- |
| s001、s002、s008–s010 | `86e8414cc33ff874c7b18b0aebdd54931483e1cbcd1093d6d30e0ab3d29d6ee7` |
| s003–s007 | `406bf28b3657236ca210cd5245857d9e66ca5928a53cae3575d5b9271cef2847` |
| s011 | `44ae35fb020c83d37806961932b42980728681efd1886b4bd28a8453a1597630` |
| s012 | `c8bd9f6c675376260db3b839adeda25db958a6a23155fc00ff9421c0fa56d582` |

[资源采样](measurements/resources.csv)按组记录双宿主空闲时的累计进程 CPU 秒数、进程专用内存和系统计数。CPU 占比取累计秒数差除以时间差（秒）和逻辑处理器数。`fps_cap=0` 表示未额外限帧。其他工作也会影响整机内存、页面读入和显存。

### 分段计时

用[同步记录](measurements/sync.jsonl)和[观测](measurements/observations.jsonl)复算时，先按上表分组。
对照[汇总工具](../summarize_sync_logs.py)核实同一批的修改结束、全部已写文件的版本和独立画面。
以下各段逐批计算后分别取中位数，不能直接用不同列的中位数相减或相加。

| 区间 | 计算方式（秒） |
| --- | --- |
| 导出前等待 | `start_wall - edit_end.wall`，以 `last_change_wall` 区分等事件和等空闲 |
| Painter 导出 | `export_s`，包括 Painter 生成暂存图片 |
| 批内其余处理 | `published_wall - start_wall - export_s`，含清单、校验、调度和写入，截止最后一次替换 |
| 发布至可见 | `viewport.wall - published_wall`，以最后一个匹配版本的重导入通知区分两段 |
| 总耗时 | `viewport.wall - edit_end.wall`，对应 `edit_to_viewport_s` |

文件可能在整批写完前已被 UE 发现。通知后的时间也包含画面采样间隔。
完整同步、无写入、失败和缺少画面对照的批次单列。界面停顿看 `stall_ms` 和空闲基线，
手绘板连续性由使用者判断。

## 两端对照的复现入口

共同条件和联合验收见 [#11](https://github.com/Alexis-Li/StoUTextureSync/issues/11)。
下列入口是已有工具，候选方案仍需验证。

- [Painter #18](https://github.com/Alexis-Li/StoUTextureSync/issues/18) 用
  [填充层修改](painter_trial.py)和[批次采集](run_trial.py)建立基线。
  `--color-only` 只改变输入。实际导出几张看清单，不能据此认定只导出一张。
- [UE #19](https://github.com/Alexis-Li/StoUTextureSync/issues/19) 用
  [观测工具](ue_observer.py)的 `reimport` 命令调用 `manual_reimport`，分别核对资产版本与独立画面。
  该入口逐张发起请求，不能据此认定批量提速。主动刷新是独立试验条件。

## 新建实验

在 Windows 新开一个 PowerShell 5.1 或更高版本的终端，从仓库根目录分段执行。用装有 Pillow 的系统 Python 3.10+。Painter 11.0 用内置 Python。准备已安装的实际项目预设和已保存的正式样本。先确认 Painter 未运行、60041 端口空闲。每个样本和尺寸新建一轮，勿复用旧目录。

## 1. 独立副本和正式插件包

Windows 路径用完整文件名，不加引号。记录打包输出的 SHA-256。环境变量只传给新进程。

```powershell
$ErrorActionPreference = 'Stop'
function Invoke-StouPython { python @args; if ($LASTEXITCODE) { throw 'Python failed' } }
function Start-StouHost($exe, $arguments, $vars) {
    $info = [Diagnostics.ProcessStartInfo]::new($exe, $arguments)
    $info.UseShellExecute = $false
    foreach ($key in $vars.Keys) { $info.EnvironmentVariables[$key] = $vars[$key] }
    [Diagnostics.Process]::Start($info)
}
$repo = (Get-Location).Path
$run = (New-Item -ItemType Directory -Path "../.tmp/stou-$([guid]::NewGuid())").FullName
New-Item -ItemType File -Path "$run/.stou-observer" | Out-Null
Copy-Item -LiteralPath (Read-Host 'Source .spp') -Destination "$run/sample.spp"
Invoke-StouPython tools/package_sp.py --out $run
Expand-Archive -LiteralPath (Get-ChildItem "$run/*-SP.zip").FullName -DestinationPath "$run/package"
$sp = Start-StouHost (Read-Host 'Painter 11.0 executable') '--enable-remote-scripting' @{
    STOU_RUN=$run; STOU_TOOLS="$repo/tools/host"
}
"$run/sample.spp"
```

只在这个 Painter 中打开打印的副本。等工程可编辑、空闲后，在 Painter Python 控制台执行。替换预设和 Texture Set 名，按真实 Tile 调整映射。示例保留五个部位，只改前四个 Tile，各三张图。服装改为普通绑定 `{"Coat": {}}`，调用 `prepare_fill("Coat")`。1K 用 `size=10`，2K 用 `11`。

```python
import os, sys
from pathlib import Path
root = Path(os.environ["STOU_RUN"])
sys.path[:0] = [str(root / "package"), os.environ["STOU_TOOLS"]]
import stou_texture_sync as sync, painter_trial
del sys.path[:2]
assert Path(sync.__file__).resolve().parent == root / "package" / "stou_texture_sync"
t = sync._trial = painter_trial.Trial(root)
name = "Body"
parts = dict(zip(range(1001, 1006), ["Face", "Body", "Arm", "Leg", "Nail"]))
plan = t.configure("<preset>", {name: {"mode": "body_part", "tile_parts": parts}}, size=10)
print([(p.final_name, p.size) for p in plan.values()])
```

确认预览、目录和部位无误。用同参数手动导出到本轮独立目录对照通道、位深和颜色空间。准备测试填充层后等变化事件收齐，再执行完整同步，确认 `src` 中是版本 A 的全套图片。若测原始工程导出，先在添加测试层之前单独比对。

```python
t.prepare_fill(name, [(0, 0), (1, 0), (2, 0), (3, 0)])
# Wait until idle before this line.
print(t.idle().request_full_sync())
```

## 2. UE 基线

回到同一终端。单独启动官方 Unreal Editor 5.7.4，不加 `-unattended`。只监控本轮 `src`，首次会自动导入其中全部 PNG。

```powershell
$project = "$run/project/StoUProbe.uproject"
$log = "$run/ue.jsonl"
$observer = "$repo/tools/host/ue_observer.py"
Invoke-StouPython prototypes/m0/ue_make_project.py "$run/project" "$run/src" --threshold 1.0
$ue = Start-StouHost (Read-Host 'Official UnrealEditor.exe') ('"{0}" -ExecCmds="py {1}"' -f $project,$observer) @{
    STOU_PROBE_ROOT=$run; STOU_PROBE_PROJECT=$project; STOU_PROBE_SOURCE="$run/src"
    STOU_PROBE_COMMANDS="$run/commands"; STOU_PROBE_LOG=$log
}
function Send-StouCommand($cmd, $values=@{}) {
    $kind = @{set='settings'; boards='observer_hooks'; report='report'; quit='observer_hooks'}[$cmd]
    if (!$kind -or $ue.HasExited -or (Read-StouEvent observer_ready).pid -ne $ue.Id) { throw 'Check UE session' }
    $id = [guid]::NewGuid().ToString()
    $path = "$run/commands/$id"
    $json = @{id=$id; cmd=$cmd; values=$values} | ConvertTo-Json -Compress
    [IO.File]::WriteAllText("$path.part", $json)
    [IO.File]::Move("$path.part", "$path.json")
    $until = (Get-Date).AddMinutes(2)
    do {
        Start-Sleep -Milliseconds 300
        $sent = Read-StouEvent command
        $reply = Read-StouEvent $kind
        if ((Read-StouEvent observer_error).id -eq $id) { throw 'Check observer_error in ue.jsonl' }
        if ($sent.id -eq $id -and $reply.wall -ge $sent.wall) { return $reply }
    } while ((Get-Date) -lt $until)
    throw 'Check ue.jsonl before retrying'
}
function Read-StouEvent($kind) {
    Get-Content -LiteralPath $log -Encoding UTF8 | ForEach-Object { $_ | ConvertFrom-Json } |
        Where-Object kind -eq $kind | Select-Object -Last 1
}
```

等 `ue.jsonl` 出现 `observer_ready` 后逐条操作。以下示例复现关闭后台节流的原生监听组。
日常对照组将 `throttle_cpu_when_not_foreground` 设为 `$true` 并核实。
原生组检查监听已开、自动创建和删除已关。定向组须在隔离工程排除同范围监听后单独测量。
关卡生成后应有 `phase=boards` 且 `bound=true`。等着色器编译完成，检查全部板面、左上角和右下角的色标，以及新报告逐图 `source_match=True`。

```powershell
(Read-StouEvent observer_ready).settings
(Send-StouCommand set @{throttle_cpu_when_not_foreground=$false; auto_reimport_threshold=1.0}).applied
Send-StouCommand boards | Format-List phase,bound,repaired
(Send-StouCommand report).textures | Format-Table source,path,source_match
```

## 3. 独立对照和实测

保持测试窗口可见、不最小化，不移动视口。只采集该 PID 的实验 UE 窗口，留存板面拼图。先拍稳定的 A 对照，确认 `report=true` 且至少三帧。然后在 Painter 控制台执行 `t.idle().set_realtime_enabled(True)`。等没有待处理任务再继续。

```powershell
$watch = @('--root',$run,'--pid',$ue.Id)
Invoke-StouPython $observer capture @watch --log $log --out "$run/ref-a" --seconds 2
```

先切到 B，再测回到 A。`--confirm-test-edit` 会改副本的填充层并替换本轮源图。每次运行用新输出目录，等 UE 完整刷新后再测下一次。比较 0.3 秒时，执行 `(Send-StouCommand set @{auto_reimport_threshold=0.3}).applied` 并核实回读，另取目录名，重复同一组 B → A。

```powershell
$trial = @('tools/host/run_trial.py') + $watch + @('--painter-pid',$sp.Id,'--confirm-test-edit')
Invoke-StouPython @trial --variant b --out "$run/warm-b"
Invoke-StouPython @trial --variant a --out "$run/test-a" --reference "$run/ref-a"
Invoke-StouPython tools/summarize_sync_logs.py --sync-log "$run/stage/sync_log_v2.jsonl" --ue-log "$run/test-a/events.jsonl" --strict-sanitize
```

核对 `changed` 实际张数。用 `--color-only` 只改颜色，或 `--burst --seconds 16` 每隔约 140 ms 交替改动 21 次，核对只产生一批。本例只传入 A 的观测，按[分段计时](#分段计时)判读。空闲基线单独在 Painter 执行 `t.idle().measure_idle_baseline(10)` 并静置十秒。

面板与恢复可在同一副本核对。关闭实时后修改填充层，等显示待同步，点击立即同步。用另一个 Python 进程持有 `plugins.stou_texture_sync.target_lock.TargetLock` 的 `src` 目录锁时再同步，确认无文件变化。释放后按提示重试。另用只读句柄保持一张变化的 PNG 打开，阻止 Windows 替换它，核对部分发布、重载后仍暂停、释放后完整同步只补缺失或不同的文件。保存副本保留开关，真正另存为后旧绑定必须停止写入。

## 4. 收尾

空闲后在 Painter 控制台执行 `t.stop()`，关闭测试副本，放弃本轮临时填充，不保存到原工程。退出专用 Painter。终端执行 `Send-StouCommand quit`，等 UE 退出，核对 `Read-StouEvent restored` 的设置与初值一致、`Read-StouEvent observer_hooks` 为 `shutdown` 且 `bound=false`。若另有改动，保留用户新值。

仅分享通过严格检查的中性同步日志、事件和汇总，以及版本和实验条件。`ue.jsonl`、配置、`private-*.json`、对照及截图、工程和素材均留本机。不要上传整个实验目录。
