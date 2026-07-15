# gdb-reader

`gdb-reader` 是一个浏览器前端 + Python 后端的 GDB/gdbserver 可视化面板。后端启动 `gdb --interpreter=mi2`，通过 GDB/MI 控制调试会话；浏览器通过本机 HTTP API 查看和操作调试状态。

## 功能

- 连接远端 `gdbserver`，支持 `target remote` 和 `target extended-remote`
- 快速反汇编：默认从 `$pc` 开始读取指令
- 快速查看内存：基于 `-data-read-memory-bytes`
- 右栏标签页：符号表、伪 C 代码、寄存器、堆栈可快速切换
- 快速查看符号表：函数、变量、类型、单个符号地址查询
- 伪 C 代码：优先调用外部反编译器生成 C 代码，失败时回退到 GDB 反汇编启发式转换
- 快速查看寄存器：读取寄存器名和值
- 快速查看堆栈：读取当前栈帧列表
- 断点管理：软件断点、条件断点、硬件断点
- 观察点管理：内存写观察点、内存读观察点、内存读写观察点
- 运行控制：continue、interrupt、step、next、finish、stepi、nexti
- 重启应用：支持 `extended-remote` + `gdbserver --multi` 场景下重新 `run`
- 原始 GDB 命令入口：支持 console 命令和 MI 命令

## 快捷键

- `F5`: Continue
- `Shift+F5`: Interrupt
- `F7` / `F11`: Step，步入
- `F8` / `F10`: Next，步过/越过
- `Shift+F11`: Finish，跳出当前函数
- `Ctrl+F7`: StepI，步入下一条机器指令
- `Ctrl+F8`: NextI，越过下一条机器指令

## 启动

要求：

- Python 3.10+
- GDB，且命令行可运行 `gdb`
- 调试端已启动 `gdbserver`

在仓库根目录执行：

```powershell
python -m gdb_reader.server --host 127.0.0.1 --port 8765 --open
```

然后打开：

```text
http://127.0.0.1:8765/
```

## CI 验证

仓库包含 `.github/workflows/ci.yml`，推送分支、创建 PR 或手动 `workflow_dispatch` 时会运行：

- `python-tests`: 在 Linux、Windows、macOS 和 Python 3.10/3.11/3.12 上运行单元测试、Python 编译检查和后端服务 smoke test
- `gdbserver-integration`: 在 Linux 上安装 `gcc/gdb/gdbserver`，编译 `tests/fixtures/debuggee.c`，验证连接、反汇编、内存、寄存器、符号、堆栈、断点、观察点和常用控制命令
- `frontend-shortcuts`: 使用 Playwright Chromium 验证 `F5/F7/F8/F10/F11/Ctrl+F7/Ctrl+F8` 等快捷键会发送正确调试动作
- `external-engines`: 下载 Ghidra 到 `engines/ghidra`，验证 headless 反编译；如果 runner 可安装 radare2/rizin，也会做对应 smoke test
- `update-packages`: 构建并校验 Windows/Linux/macOS 更新包结构

如果需要固定 Ghidra 版本，可以在 GitHub 仓库变量里设置 `GHIDRA_RELEASE_TAG`。

## 安装与更新

仓库包含 `.github/workflows/release.yml`。推送 `v*` tag 时会生成 GitHub Release 包：

- `gdb-reader-windows-x64-<version>.zip`
- `gdb-reader-linux-x64-<version>.tar.gz`
- `gdb-reader-macos-x64-<version>.tar.gz`

这些包内包含 `github-update.ps1` 或 `github-update.sh`，并带有项目安装脚本。Windows 示例：

```powershell
.\github-update.ps1 -Repo hvhghv/gdb-reader -Channel release -Mode install -NamePattern 'gdb-reader-windows-x64*.zip' -InstallDir C:\tools\gdb-reader
```

Linux 示例：

```sh
./github-update.sh --repo hvhghv/gdb-reader --channel release --mode install --name-pattern 'gdb-reader-linux-x64*.tar.gz' --install-dir "$HOME/.local/gdb-reader"
```

卸载：

```powershell
.\github-update.ps1 -Uninstall -InstallDir C:\tools\gdb-reader -PackageName gdb-reader
```

```sh
./github-update.sh --uninstall --install-dir "$HOME/.local/gdb-reader" --package-name gdb-reader
```

页面顶部的“检查更新”按钮只查询 `hvhghv/gdb-reader` 的 GitHub Release 并打开发布页；实际下载、覆盖安装和卸载由上述更新脚本执行。

## gdbserver 示例

Linux 调试端：

```sh
gdbserver :2345 ./your-program
```

主机端页面中填写：

- `GDB`: `gdb`
- `ELF/符号文件`: 本机上的 `./your-program` 或交叉编译 ELF 路径
- `gdbserver`: `调试端IP:2345`
- `模式`: `remote`

交叉调试时，把 `GDB` 改为对应工具链的 GDB，例如 `arm-none-eabi-gdb` 或 `aarch64-linux-gnu-gdb`。

如果要使用“重启应用”，目标端应使用 multi 模式：

```sh
gdbserver --multi :2345
```

主机端页面中选择：

- `模式`: `extended-remote`
- `重启配置 / 远端程序`: 目标机上的程序路径，例如 `/opt/demo/bin/sample_app`
- `重启配置 / 启动参数`: 例如 `--profile test 1`

普通 `target remote` 模式只能调试已经由 `gdbserver :2345 ./app args` 启动的进程，GDB 无法可靠地从主机端重新拉起该进程。

Windows 上如果提示找不到 `gdb`，在页面的 `GDB` 输入框填写完整路径，例如：

```text
C:\software\arm-none-eabi\bin\arm-none-eabi-gdb.exe
```

## 外部反编译器

右栏 `伪 C` 标签支持以下外部反编译器：

- `auto`: 自动查找 Ghidra Headless、radare2/r2ghidra、radare2 pdc、rizin
- `Ghidra`: 调用 `analyzeHeadless`，仓库内置 `scripts/ghidra/GdbReaderDecompile.java`
- `r2ghidra`: 调用 `r2 -A` 后执行 `pdg`
- `r2 pdc`: 调用 `r2 -A` 后执行 `pdc`
- `rizin ghidra` / `rizin pdc`: 调用 rizin 对应命令
- `内部兜底`: 不调用外部工具，只使用 GDB 反汇编启发式转换

外部反编译器依赖连接配置中的 `ELF/符号文件`，该文件必须是主机本机存在的 ELF 路径。工具路径可在页面中留空自动发现，也可以填写完整路径，例如：

```text
C:\software\ghidra_12.1_DEV\support\analyzeHeadless.bat
```

为了减少对系统安装路径的依赖，项目内置 `engines/` 目录作为本地反编译器目录。自动发现顺序为：

1. 页面中显式填写的工具路径
2. `repo/engines/` 下的本地引擎
3. 环境变量和系统常见安装路径
4. `PATH`

推荐放置方式：

```text
engines/
  ghidra/support/analyzeHeadless.bat
  radare2/bin/r2.exe
  rizin/bin/rizin.exe
```

也可以用脚本把已有的便携版引擎复制进项目，例如：

```powershell
.\scripts\install-local-engine.ps1 -Engine ghidra -Source C:\software\ghidra_12.1_DEV
```

实际引擎文件体积较大，`engines/.gitignore` 默认不会把它们提交进 git。

## API 摘要

- `POST /api/session/connect`: 启动 GDB 并连接 gdbserver
- `POST /api/session/disconnect`: 断开会话
- `POST /api/control`: 运行控制，body 示例 `{"action":"continue"}`
- `GET /api/disassemble?address=$pc&count=32`
- `GET /api/decompiler/tooling?tool=auto`
- `GET /api/decompile?address=0x1000&name=main&count=256&tool=auto&tool_path=&timeout=90`
- `GET /api/memory?address=$sp&count=128`
- `GET /api/registers`
- `GET /api/symbols?kind=functions&query=main&limit=300`
- `GET /api/stack`
- `GET /api/breakpoints`
- `POST /api/breakpoints`
- `DELETE /api/breakpoints/{number}`
- `POST /api/breakpoints/{number}/enable`
- `POST /api/breakpoints/{number}/disable`
- `POST /api/breakpoints/{number}/condition`
- `POST /api/command`: 执行原始 GDB console 或 MI 命令

断点 body 示例：

```json
{
  "kind": "conditional",
  "location": "main",
  "condition": "argc > 1"
}
```

内存读写观察点 body 示例：

```json
{
  "kind": "watch-access",
  "location": "*(int*)0x20000000"
}
```

## 注意

默认只监听 `127.0.0.1`。如果绑定到 `0.0.0.0`，任何能访问该端口的人都可以通过面板执行 GDB 命令，因此只应在可信网络中使用。
