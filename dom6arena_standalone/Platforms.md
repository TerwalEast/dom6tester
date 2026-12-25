# 平台适配

## Windows 入口

双击 `Launch-Dom6Tester.cmd`，或在本目录运行 `py -3 -B -X utf8 -m dom6arena`。启动器依次尝试 `DOM6_DESKTOP_PYTHON`、`py -3` 和 `python`，需要 Python 3.10 或更高版本。

Windows 适配集中在 [platforms/windows.py](dom6arena/platforms/windows.py)。路径、启动、进程取消和文件选择已有实现，普通结算不依赖调试器。Windows 已做模拟测试，仍需实机验证游戏的行为。

| 需要核对的行为 | Windows 适配点 |
| --- | --- |
| 用户目录、Steam 注册表和额外游戏库 | `user_data`、`steam_roots` |
| 游戏文件名、选择器和程序路径 | `executable`、`engine_filter`、`executable_file`、`resolve_engine` |
| 游戏资源、存档和日志位置 | `assets`、`engine_environment`、`engine_log` |
| 无窗口结算与手动打开回放 | `headless_flags`、`launch_options`，后者用 `viewer=True` 区分回放 |
| 任务进程和取消 | `session_options`、`install_worker_cleanup`、`stop` |
| 详细战斗日志 | `capture`、`capture_hint` |

共用默认值定义在 [platforms/base.py](dom6arena/platforms/base.py)，Windows 的差异只需在 `Windows` 类覆盖。建局、自动结算与回放共用游戏启动配置。批量任务只结束自己的进程树。

## 可选的详细日志采集

`Windows.capture()` 目前返回 `None`。网页自动隐藏单场和批量采集选项，仍可查看普通战报和已有详细日志。

需要启用采集时，让该方法返回满足 [Capture](dom6arena/platforms/base.py) 的对象。缺少采集环境时仍返回 `None`。

| 方法 | 职责 |
| --- | --- |
| `verify(engine)` | 批次开始前检查本地工具和游戏版本，无法采集时抛出 `ValueError` |
| `host_command(args)` | 在工作进程中检查程序并返回带采集器的结算命令参数列表 |
| `read(run)` | 读取本场独立工作目录中的记录，返回 `CapturedBattle` 并清理临时采集文件 |

批次检查和单场结算运行在不同进程中。每场的 `host_command` 与 `read` 使用同一对象。记录行格式为 `[单位编号 A, 单位编号 B, 级别 1–4, 标志 0 或 1, 文本]`。保留事件顺序和编号 0，发生截断时设置 `truncated=True`。

[combat_journal.py](dom6arena/combat_journal.py) 校验双方回放、种子、省份和胜方，写入通用的压缩日志。归档读取和统计不加载平台采集器。

### 回放补抓

提供可选的 `replay_command(engine, game)` 方法即可启用回放入口。该方法返回播放指定临时存档的窗口命令，复用 `read(run)` 读取记录。采集器写完后将临时表原子改名为 `combat.table`，失败时写入 `combat.error`。如调试器退出时会留下游戏进程，可提供 `close_replay(run, command)` 关闭本次启动的窗口。任务独立于批量结算，可单独取消。回放的种子、攻守方、省份、胜方及战前战后校验值由 [jobs/recapture.py](dom6arena/jobs/recapture.py) 核对。

实现 `auto_replay_command(engine, game, nation, seed)` 可启用自动补抓和多选队列。请求中的 `games` 是同一档案的场次列表，单个 `game` 保留手动播放。后端先核对双方战报，再为自动回放创建仅含选定视角的临时存档。每次只启动一个窗口，完成一场就发布一份日志。

macOS 的 [replay_controls.py](dom6arena/platforms/replay_controls.py) 在本次回放进程内读取游戏日志，按选国、战报和战场三个界面依次向本窗口的 AppKit 事件队列投递回车、V 和 T。每步在运行目录创建 `replay.1`、`replay.2`、`replay.3` 标记，出错时将原因写入 `replay.error`。快进后停止监听绘制事件，后端通过引擎日志增长检查回放进度。

## 模块分工

| 位置 | 职责 |
| --- | --- |
| [desktop_web/](dom6arena/desktop_web/) | 网页只读取 `settings.capabilities`，路径和系统操作交给本地接口 |
| [desktop_web.py](dom6arena/desktop_web.py) | 本地 HTTP 会话、路由和任务编号 |
| [desktop_jobs.py](dom6arena/desktop_jobs.py) 和 [desktop_backend.py](dom6arena/desktop_backend.py) | 子进程通信、进度、取消和请求分发 |
| [jobs/](dom6arena/jobs/) | 查阅回合、固定快照、单场执行、批量调度和打开回放 |
| [arena/](dom6arena/arena/) | 解析参战来源、生成地图、复制部队和神祇、恢复准备回合后的脚本 |
| [config.py](dom6arena/config.py) 和 [runner.py](dom6arena/runner.py) | 每场独立的游戏目录、环境、进程和日志 |
| [platform_paths.py](dom6arena/platform_paths.py) 和 [portable_paths.py](dom6arena/portable_paths.py) | 本机路径发现与跨系统档案文件名校验 |

## 目录设置

| 环境变量 | 用途 |
| --- | --- |
| `DOM6_DIR` | 游戏安装目录或可执行文件 |
| `DOM6_SAVE` | 主存档目录，也是自动备份来源和历史回合副本的写入目标。方案编辑窗口使用自己的存档目录 |
| `DOM6_APPDATA`、`DOM6_CONF` | 按顺序指定用户数据目录，默认 Windows 为 `%APPDATA%\Dominions6`，macOS 为 `~/.dominions6` |
| `DOM6_LOCALMAPS`、`DOM6_MODS` | 额外的地图和 Mod 目录 |
| `DOM6_DESKTOP_OUTPUT` | 指定输出位置，默认沿用工作区的 `arena_runs` 或使用 `~/Dom6Tester/arena_runs` |

迁移时复制完整的输出目录，在「路径设置」中重新选择本机游戏和输出位置。

## 回归检查

在本目录执行 `py -3 -B -X utf8 -m unittest discover -s tests`。macOS 将 `py -3` 换成 `python3`。前端测试使用 `node --test tests/*.js`，运行应用无需 Node。

Windows 实机验证可用一份独立存档副本按以下顺序进行。

1. 在含空格和中文的目录启动，检查默认存档、额外 Steam 库、地图和 Mod。
2. 创建战术方案，检查双方同回合的 `.trn` 和 `.2h`，核对原档和安装目录未被改写。
3. 单场结算后再并行运行两场，核对回合、种子、战报和独立的日志。
4. 打开一场回放，取消另一项批量测试，确认回放窗口不受影响。
5. 载入 Mac 上的旧档案，查看详细日志，打开压缩回放，从战报创建方案，派生并在游戏里编辑，然后验证原局测试。
