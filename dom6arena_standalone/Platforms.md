# 本地网页版的平台适配

## 启动与验证范围

从本目录启动，需要 Python 3.10 或更新版本。网页由本机 Python 服务提供，生成和结算需要已安装的 Dominions 6。旧版 `dist/Dom6Arena.exe` 仍使用原来的桌面界面。

| 环境 | 入口 | 验证范围 |
| --- | --- | --- |
| macOS | `Launch-Dom6Tester.command`，使用 Safari | 已在 ARM64、游戏 6.40 上验证战前档、自动结算、并行采集和历史读取 |
| Windows | `Launch-Dom6Tester.cmd`，使用默认浏览器 | 已模拟平台分支并测试路径和命令构造，尚待实机验证 |
| Linux | 在本目录执行 `python3 -B -m dom6arena.desktop_web` | 提供 Steam 路径和 `dom6_amd64` 查找逻辑，尚待实机验证 |

启动脚本不安装 Python，不改系统设置。可以设置 `DOM6_DESKTOP_PYTHON` 指向解释器，也可以追加 `--no-browser` 只启动本地服务。服务绑定到 `127.0.0.1` 的临时端口，页面地址含本次会话的随机令牌。

## 路径和归档

| 设置 | 用途 |
| --- | --- |
| `DOM6_DIR` | 优先查找指定安装目录或游戏程序。之后查找工作区、程序附近目录和 Steam 游戏库 |
| `DOM6_SAVE` | 指定主存档目录。也用于自动备份的来源判定和战前副本的写入目标 |
| `DOM6_APPDATA`、`DOM6_CONF` | 依次指定用户数据根目录。默认 Windows 使用 `%APPDATA%\Dominions6`，其余平台使用 `~/.dominions6` |
| `DOM6_LOCALMAPS`、`DOM6_MODS` | 增加本机地图和 Mod 搜索目录 |
| `DOM6_DESKTOP_OUTPUT` | 覆盖输出位置。已有工作区沿用 `arena_runs`，独立部署可使用 `~/Dom6Tester/arena_runs` |

选择主目录下的一局，后端会分别返回存档目录和首选战役。路径以本机格式输入。移动档案时保留整个 `Arena…` 或 `Plan…` 目录，在新机器上指定本机游戏程序和输出目录。已保存的程序地址仅是旧配置的一部分，网页打开回放和复测都会使用当前选择的程序。旧档里的绝对路径只用于识别文件名，复测重新校验本地快照。归档中重复文件名、越界引用和非法 Mod 路径会被拒绝。

## 模块接口

- `platform_paths.py` 管理路径、游戏参数和子进程环境。`desktop_platform.py` 负责浏览器、文件选择和能力声明。macOS 采用原生选择器，其他支持 Tk 的桌面环境在独立进程中选择路径，缺少 Tk 时可手动填写。
- `desktop_web.py` 负责 HTTP 路由和本地会话。`desktop_web/api.js` 统一请求和任务轮询。网页通过 `settings.capabilities` 判断是否展示功能，交由 `POST paths` 处理路径。任务接口返回 `task`，进度和取消请求携带同一编号。进度中的 `entry` 可直接用于档案查询。
- `desktop_jobs.py` 管理 Python 子进程、UTF-8 通信和取消范围。POSIX 使用任务进程组，Windows 针对该任务的 PID 调用 `taskkill /T /F`。手动打开的回放在独立进程中运行。
- `turn_sources.py` 共用同回合文件、命令与 Mod 解析。`desktop_backend.py` 调度每场试验。每个工作进程通过 `config.EngineRun` 明确指定可执行文件、工作目录、用户数据与构建输出，游戏安装目录中无需创建链接或放置测试日志。
- `battle_views.py` 读取归档。`combat_capture.py` 负责新采集的环境和游戏版本校验。没有采集能力时，普通结算和已归档的详细日志仍可使用。

## 回归检查

在本目录运行 `python3 -B -m unittest discover -s tests` 和 `node --test tests/*.js`。Node 只用于前端测试。Windows 下 Python 命令可换成 `py -3`。

新平台实机验证时，先在独立测试目录中使用一份可丢弃的本地存档副本。

1. 检查默认存档、非默认 Steam 库、带空格和中文的目录、地图、Mod 与双方编队。
2. 建一场战前档，核对两国回合和命令文件，确认安装目录及源存档未被写入。
3. 自动结算一场，确认回合推进、主机日志与战报匹配。再并行结算，确认各场日志及回放相互独立。
4. 取消测试并重新开始，确认没有遗留测试进程，手动打开的游戏不受影响。
5. 复制一份其他系统生成的完整档案，检查旧日志、压缩回放、复测、战前导出和主存档备份。

