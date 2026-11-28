# dupefinder

一个**零依赖、跨平台**的 Python 命令行工具：按文件内容（SHA-256）找出重复文件，并可在确认后删除多余副本。

[English summary](#english-summary) · [MIT License](LICENSE)

## 特性

- **两阶段扫描**：先按文件大小分组，只对大小相同的文件计算 SHA-256 —— 结果准确，且不会读取明显不可能重复的文件。
- **默认只读**：不加 `--delete` 时不会修改任何文件，只输出报告。
- **删除前确认**：交互式确认，或显式传入 `--yes`；支持 `--keep first|oldest|newest` 选择保留哪一份。
- **灵活过滤**：支持多个目录/文件、`--min-size`、可重复的 `--exclude` glob、符号链接开关。
- **脚本友好**：`--json` 输出结构化结果，方便接入 CI、定时任务或其他程序。
- **避免重复统计**：重叠目录、硬链接只会统计一次。
- **零第三方依赖**：仅使用标准库，支持 Python 3.9+，可在 Windows / macOS / Linux 运行。
- **完整工程化**：内置单元测试、GitHub Actions CI、`pyproject.toml`、类型标注与 MIT 协议。

## 环境要求

- Python 3.9 或更高版本
- 无任何第三方运行时依赖

## 安装

从源码安装（推荐，安装后可全局使用 `dupefinder` 命令）：

```bash
git clone https://github.com/<your-name>/dupefinder.git
cd dupefinder
python -m pip install -e .
```

> Windows 上如果 `python` 命令不可用（例如被指向 Microsoft Store），请改用 `py -3`，例如 `py -3 -m pip install -e .`。

也可以不安装，直接在项目根目录运行：

```bash
python -m dupefinder --help
```

如果使用 [pipx](https://pipx.pypa.io/)：

```bash
pipx install .
```

## 快速开始

```bash
# 扫描一个目录（只报告，不改动文件）
dupefinder ~/Downloads

# 只扫描不小于 10 MiB 的文件
dupefinder D:/Photos --min-size 10M

# 排除 .git 目录和临时文件，输出 JSON
dupefinder . --exclude ".git" --exclude "*.tmp" --json

# 删除多余副本，保留修改时间最旧的一份（会先要求确认）
dupefinder ~/Music --delete --keep oldest
```

> Windows 路径建议使用正斜杠（`D:/Photos`），或在 PowerShell 中给含空格的路径加引号。

### 输出示例

```text
$ dupefinder ~/Pictures --min-size 1M
Scanned 1284 file(s), 3.7 GiB.
Found 2 duplicate group(s): 2 redundant file(s), 22.4 MiB reclaimable.

[1] 20.1 MiB x 2 copies  sha256:9f2c1a7b3d4e...
    /home/me/Pictures/2024/trip/IMG_001.jpg
    /home/me/Pictures/backup/IMG_001.jpg

[2] 2.3 MiB x 2 copies  sha256:1b7e5c0a9f21...
    /home/me/Pictures/wallpaper.png
    /home/me/Pictures/old/wallpaper.png
```

没有重复文件时：

```text
Scanned 12 file(s), 8.4 MiB.
No duplicate files found.
```

### JSON 输出

`--json` 会输出如下结构（省略了部分内容）：

```json
{
  "groups": [
    {
      "sha256": "9f2c1a7b3d4e...",
      "size": 21076377,
      "copies": 2,
      "wasted_bytes": 21076377,
      "files": [
        "/home/me/Pictures/2024/trip/IMG_001.jpg",
        "/home/me/Pictures/backup/IMG_001.jpg"
      ]
    }
  ],
  "summary": {
    "groups": 1,
    "duplicate_files": 1,
    "wasted_bytes": 21076377,
    "files_scanned": 1284,
    "bytes_scanned": 3972844748
  }
}
```

## 命令行选项

| 选项 | 说明 |
| --- | --- |
| `PATH ...` | 一个或多个要扫描的文件/目录（必填） |
| `--min-size SIZE` | 忽略小于该大小的文件，如 `512`、`10K`、`1.5M`、`2GiB`；默认 `1`（跳过空文件） |
| `--exclude GLOB` | 跳过名称或完整路径匹配 GLOB 的文件/目录；可重复使用 |
| `--follow-symlinks` | 遍历时跟随符号链接（默认跳过） |
| `--json` | 输出 JSON 而非文本报告 |
| `--delete` | 删除多余副本，每组保留一份；默认需要确认 |
| `--keep {first,oldest,newest}` | 删除时保留哪一份：路径字典序最小 / 修改时间最旧 / 最新；默认 `first` |
| `--yes` | 跳过确认提示（仅与 `--delete` 搭配） |
| `--version` | 显示版本号 |

### 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | 扫描成功（无论是否发现重复文件）；或删除全部成功 |
| `1` | 部分文件删除失败 |
| `2` | 参数错误、路径不存在，或非交互环境下使用 `--delete` 却没有 `--yes` |
| `130` | 用户在确认时取消 |

## 安全说明

- **默认不删除**。请先运行一次不带 `--delete` 的命令，检查报告中的路径和哈希前缀。
- `--delete` 使用 `unlink` 直接删除，**不会进入回收站/废纸篓**。重要数据请先备份。
- 建议先用 `--keep oldest` 或 `--keep newest` 明确保留策略；`--keep first` 只按路径排序，不具备业务含义。
- 只有大小和 SHA-256 都相同的文件才会被归为一组；哈希碰撞在现实中可以忽略，但仍建议对关键数据保留备份。

## 作为 Python 库使用

```python
from pathlib import Path

from dupefinder.core import delete_duplicates, find_duplicates

result = find_duplicates(
    [Path.home() / "Downloads"],
    min_size=1024,
    exclude=["*.tmp", ".git"],
)

for group in result.groups:
    print(f"{group.size} bytes, {group.count} copies")
    for path in group.paths:
        print("  ", path)

# 确认后再删除，保留最旧的一份
# delete_duplicates(result.groups, keep="oldest")
```

## 开发与测试

```bash
# 运行全部单元测试（仅标准库 unittest，无需安装 pytest）
python -m unittest discover -s tests -v

# 本地安装后检查命令行入口
dupefinder --version
```

CI 配置见 [.github/workflows/ci.yml](.github/workflows/ci.yml)，会在 push / pull request 时于 Ubuntu、Windows、macOS 上运行测试。

## 推送到 GitHub

先在 GitHub 上创建一个**空仓库**（不要勾选自动生成 README、.gitignore 或 LICENSE，避免冲突），然后在本项目目录执行：

```bash
git init
git add .
git commit -m "Initial commit: dupefinder"
git branch -M main
git remote add origin https://github.com/<your-name>/dupefinder.git
git push -u origin main
```

推送后，GitHub Actions 会自动运行测试。若想在 README 顶部显示 CI 徽章，取消下面这行注释并替换用户名：

```markdown
<!-- ![CI](https://github.com/<your-name>/dupefinder/actions/workflows/ci.yml/badge.svg) -->
```

## 项目结构

```text
dupefinder/
├── .github/
│   └── workflows/
│       └── ci.yml          # GitHub Actions：多系统 × 多 Python 版本测试
├── dupefinder/
│   ├── __init__.py         # 版本号
│   ├── __main__.py         # python -m dupefinder 入口
│   ├── cli.py              # 命令行参数与报告输出
│   ├── core.py             # 扫描、哈希、删除逻辑
│   └── py.typed            # PEP 561 类型标记
├── tests/
│   ├── test_cli.py         # CLI 端到端测试
│   └── test_core.py        # 核心逻辑单元测试
├── .gitignore
├── LICENSE
├── pyproject.toml
└── README.md
```

## English summary

`dupefinder` is a zero-dependency Python CLI that finds byte-identical files by
comparing sizes first and then SHA-256 digests, and can optionally delete the
redundant copies while keeping the `first`, `oldest`, or `newest` one. It scans
multiple roots, supports size filters, glob exclusions, symlink control, and
JSON output, and runs on Windows, macOS, and Linux with Python 3.9+.

```bash
pip install -e .
dupefinder /path/to/scan --min-size 1M
dupefinder /path/to/scan --delete --keep oldest
```

## License

[MIT](LICENSE) © 2026 dupefinder contributors
