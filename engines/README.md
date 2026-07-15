# 本地反编译引擎目录

后端会优先从本目录查找反编译器，然后才查找环境变量、系统常见安装路径和 `PATH`。

推荐目录结构：

```text
engines/
  ghidra/
    support/
      analyzeHeadless.bat
  radare2/
    bin/
      r2.exe
  rizin/
    bin/
      rizin.exe
```

页面里的“反编译器路径”可以留空，让后端自动查找本目录；也可以填写相对路径，例如：

```text
engines/ghidra
engines/ghidra/support/analyzeHeadless.bat
engines/radare2/bin/r2.exe
```

这些引擎通常体积较大，`engines/.gitignore` 默认不会把实际引擎文件提交进 git，只保留目录骨架。

如果本机已经安装了 Ghidra，可以在项目根目录运行：

```powershell
.\scripts\install-local-engine.ps1 -Engine ghidra -Source C:\software\ghidra_12.1_DEV
```

复制完成后重启 `gdb-reader` 后端即可生效。
