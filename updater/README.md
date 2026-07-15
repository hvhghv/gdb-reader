# GitHub updater

This directory contains the generic update scripts used in release packages:

- `ps1/github-update.ps1` for Windows / PowerShell
- `sh/github-update.sh` for Linux and macOS

The package-specific install and uninstall logic lives under `packaging/`.

Examples:

```powershell
.\github-update.ps1 -Repo hvhghv/gdb-reader -Channel release -Mode install -NamePattern 'gdb-reader-windows-x64*.zip' -InstallDir C:\tools\gdb-reader
```

```sh
./github-update.sh --repo hvhghv/gdb-reader --channel release --mode install --name-pattern 'gdb-reader-linux-x64*.tar.gz' --install-dir "$HOME/.local/gdb-reader"
```
