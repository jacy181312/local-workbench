#!/usr/bin/env python3
"""安全更新本地工作台，只替换发布包白名单中的程序文件。

更新包必须带 VERSION.json 和 RELEASE_MANIFEST.sha256。脚本先在临时目录
校验 ZIP，不执行包内代码；运行中的工作台只在确认是本目录的 Python
serve.py 且监听指定端口时才会停止。数据、设置、密码和书架目录不在白名单中。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile


UPDATE_TOOL_VERSION = 1
DEFAULT_PORT = 8766
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_PACKAGE_BYTES = 128 * 1024 * 1024
MANIFEST = "RELEASE_MANIFEST.sha256"
VERSION = "VERSION.json"

# 这份列表是更新边界。数据、认证、设置、数据库、环境文件和未知文件均拒绝。
UPDATE_FILES = frozenset({
    ".gitignore",
    "CHANGELOG.md",
    "LICENSE",
    "README.md",
    "THIRD_PARTY_NOTICES.md",
    "index.html",
    "news_feed.py",
    "schedule_tools.py",
    "serve.py",
    "settings.example.json",
    "tools_extra.css",
    "tools_extra.js",
    "tools_extra.py",
    "vendor/lunar.js",
    "workbench.css",
    "workbench.js",
    "workbench_store.py",
    "workbench_usage.py",
    "使用说明.md",
    "启动工作台.cmd",
    "更新工作台.cmd",
    "更新工作台.py",
    VERSION,
})


class UpdateError(RuntimeError):
    pass


def _safe_rel(raw: str) -> str:
    value = str(raw or "").replace("\\", "/")
    path = PurePosixPath(value)
    if not value or value.startswith("/") or path.drive or ".." in path.parts:
        raise UpdateError(f"更新包路径不安全：{raw}")
    return path.as_posix()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_package_copy(source: Path, temp_root: Path) -> Path:
    """复制目录或安全解压 ZIP，返回包含 VERSION.json 的目录。"""
    source = source.expanduser().resolve()
    if not source.exists():
        raise UpdateError(f"找不到更新包：{source}")
    if source.is_dir():
        candidate = source
        if not (candidate / VERSION).is_file():
            children = [item for item in candidate.iterdir() if item.is_dir() and (item / VERSION).is_file()]
            if len(children) == 1:
                candidate = children[0]
        if not (candidate / VERSION).is_file():
            raise UpdateError("更新目录缺少 VERSION.json。")
        return candidate
    if source.suffix.casefold() != ".zip":
        raise UpdateError("更新包必须是 ZIP 文件或已解压的更新目录。")
    if source.stat().st_size > MAX_PACKAGE_BYTES:
        raise UpdateError("更新 ZIP 超过 128 MB 限制。")
    extract_root = temp_root / "package"
    extract_root.mkdir(parents=True, exist_ok=True)
    seen = set()
    with zipfile.ZipFile(source) as archive:
        total = 0
        for info in archive.infolist():
            rel = _safe_rel(info.filename)
            if rel in seen:
                raise UpdateError(f"更新包包含重复文件：{rel}")
            seen.add(rel)
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise UpdateError(f"更新包不允许符号链接：{rel}")
            if info.is_dir():
                continue
            if info.file_size > MAX_FILE_BYTES:
                raise UpdateError(f"更新包单文件过大：{rel}")
            total += info.file_size
            if total > MAX_PACKAGE_BYTES:
                raise UpdateError("更新包解压内容超过 128 MB 限制。")
            target = extract_root / Path(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info, "r") as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
    if (extract_root / VERSION).is_file():
        return extract_root
    children = [item for item in extract_root.iterdir() if item.is_dir() and (item / VERSION).is_file()]
    if len(children) == 1:
        return children[0]
    raise UpdateError("更新 ZIP 缺少 VERSION.json 或包含多个包目录。")


def _read_package(package: Path) -> tuple[dict, list[str]]:
    version_path = package / VERSION
    manifest_path = package / MANIFEST
    try:
        version = json.loads(version_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise UpdateError("VERSION.json 无法读取或不是有效 JSON。") from error
    if not isinstance(version, dict) or not str(version.get("name") or "").strip():
        raise UpdateError("VERSION.json 缺少更新包名称。")
    try:
        tool_version = int(version.get("updateToolVersion") or 0)
    except (TypeError, ValueError) as error:
        raise UpdateError("VERSION.json 的更新工具版本无效。") from error
    if tool_version > UPDATE_TOOL_VERSION:
        raise UpdateError("更新包需要更高版本的更新工具。")
    declared = version.get("files")
    if declared is not None:
        if not isinstance(declared, list) or any(not isinstance(item, str) for item in declared):
            raise UpdateError("VERSION.json 的 files 字段无效。")
        declared_files = [_safe_rel(item) for item in declared]
    else:
        declared_files = sorted(UPDATE_FILES)
    if set(declared_files) != set(UPDATE_FILES):
        raise UpdateError("更新包文件清单与安全白名单不一致。")
    actual = []
    for path in package.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(package).as_posix()
        if rel == MANIFEST:
            continue
        if rel not in UPDATE_FILES:
            raise UpdateError(f"更新包含有未授权文件：{rel}")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise UpdateError(f"更新文件过大：{rel}")
        actual.append(rel)
    if set(actual) != set(UPDATE_FILES):
        missing = sorted(set(UPDATE_FILES) - set(actual))
        raise UpdateError("更新包缺少文件：" + ", ".join(missing))
    try:
        lines = manifest_path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise UpdateError("更新包缺少 RELEASE_MANIFEST.sha256。") from error
    hashes = {}
    for line in lines:
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or len(parts[0]) != 64 or any(char not in "0123456789abcdefABCDEF" for char in parts[0]):
            raise UpdateError("RELEASE_MANIFEST.sha256 格式无效。")
        rel = _safe_rel(parts[1].strip())
        if rel in hashes or rel not in UPDATE_FILES:
            raise UpdateError(f"清单包含未授权或重复文件：{rel}")
        hashes[rel] = parts[0].casefold()
    if set(hashes) != set(UPDATE_FILES):
        raise UpdateError("RELEASE_MANIFEST.sha256 文件清单不完整。")
    for rel, expected in hashes.items():
        actual_hash = _sha256(package / rel)
        if actual_hash != expected:
            raise UpdateError(f"文件校验失败：{rel}")
    return version, sorted(actual)


def _powershell_path() -> str:
    windir = os.environ.get("WINDIR")
    if windir:
        candidate = Path(windir) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if candidate.is_file():
            return str(candidate)
    return "powershell.exe"


def _ps(script: str, env: dict[str, str], check: bool = True) -> str:
    merged = os.environ.copy()
    merged.update(env)
    result = subprocess.run(
        [_powershell_path(), "-NoProfile", "-NonInteractive", "-Command", script],
        env=merged, capture_output=True, text=True, timeout=30,
    )
    if check and result.returncode:
        detail = (result.stderr or result.stdout).strip().splitlines()[-1:]
        raise UpdateError("Windows 服务操作失败。" + (" " + detail[0] if detail else ""))
    return result.stdout.strip()


def _listener(root: Path, port: int) -> int | None:
    if os.name != "nt":
        return None
    script = r'''
$ErrorActionPreference = "Stop"
$port = [int]$env:WB_UPDATE_PORT
$root = [IO.Path]::GetFullPath($env:WB_UPDATE_ROOT).TrimEnd('\')
$scriptPath = [IO.Path]::Combine($root, 'serve.py')
$rows = @(Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
if ($rows.Count -eq 0) { exit 0 }
if ($rows.Count -ne 1) { exit 11 }
$row = $rows[0]
$process = Get-CimInstance Win32_Process -Filter "ProcessId=$($row.OwningProcess)"
$command = [string]$process.CommandLine
if ([string]$process.ExecutablePath -notmatch '(?i)pythonw?\.exe$') { exit 12 }
if ($command.ToLowerInvariant().IndexOf($scriptPath.ToLowerInvariant()) -lt 0) { exit 13 }
if ($command -notmatch ("(?i)(^|\s)--port\s+" + $port + "(\s|$)")) { exit 14 }
Write-Output $row.OwningProcess
'''
    output = _ps(script, {"WB_UPDATE_ROOT": str(root), "WB_UPDATE_PORT": str(port)}, check=True)
    if not output:
        return None
    try:
        return int(output.splitlines()[-1].strip())
    except ValueError as error:
        raise UpdateError("无法确认工作台监听进程。") from error


def _stop_listener(root: Path, port: int, pid: int) -> None:
    script = r'''
$ErrorActionPreference = "Stop"
$port = [int]$env:WB_UPDATE_PORT
$rows = @(Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
if ($rows.Count -ne 1 -or $rows[0].OwningProcess -ne [int]$env:WB_UPDATE_PID) { throw 'listener changed' }
Stop-Process -Id ([int]$env:WB_UPDATE_PID) -Force -ErrorAction Stop
'''
    _ps(script, {"WB_UPDATE_ROOT": str(root), "WB_UPDATE_PORT": str(port), "WB_UPDATE_PID": str(pid)})
    for _ in range(80):
        if _listener(root, port) is None:
            return
        time.sleep(0.15)
    raise UpdateError("工作台服务没有在预期时间内停止。")


def _restart(root: Path, launcher: Path, port: int) -> None:
    if not launcher.is_file():
        raise UpdateError("找不到启动脚本，无法恢复工作台服务。")
    if os.name != "nt":
        subprocess.Popen([sys.executable, str(root / "serve.py"), "--port", str(port)], cwd=root, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=0.5).close()
                return
            except Exception:
                time.sleep(0.2)
        raise UpdateError("工作台服务没有成功恢复。")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(["cmd.exe", "/d", "/c", str(launcher)], cwd=root, creationflags=flags)
    for _ in range(100):
        if _listener(root, port) is not None:
            return
        time.sleep(0.2)
    raise UpdateError("工作台服务没有成功恢复。")


def _under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _prompt_package(raw: str | None) -> Path:
    if raw:
        return Path(raw.strip().strip('"'))
    try:
        value = input("请拖入更新 ZIP 或输入其路径，然后按回车：").strip().strip('"')
    except EOFError as error:
        raise UpdateError("没有提供更新包路径。") from error
    if not value:
        raise UpdateError("没有提供更新包路径。")
    return Path(value)


def main() -> int:
    parser = argparse.ArgumentParser(description="安全更新本地网页工作台")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--package", type=Path)
    parser.add_argument("--sha256", help="可选：下载 ZIP 的 SHA-256")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--launcher", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--yes", action="store_true", help="跳过确认，仅用于已审阅的自动化调用")
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    if not root.is_dir() or not (root / "serve.py").is_file():
        raise UpdateError("工作台目录无效：缺少 serve.py。")
    package_path = _prompt_package(str(args.package) if args.package else None).expanduser().resolve()
    if package_path == root or _under(package_path, root / "数据"):
        raise UpdateError("更新包不能是工作台目录本身或数据目录中的路径。")
    if args.sha256:
        if not package_path.is_file():
            raise UpdateError("--sha256 只支持 ZIP 文件。")
        expected_zip_hash = args.sha256.strip().casefold()
        if len(expected_zip_hash) != 64 or any(c not in "0123456789abcdef" for c in expected_zip_hash):
            raise UpdateError("--sha256 不是有效的 SHA-256。")
        if _sha256(package_path) != expected_zip_hash:
            raise UpdateError("更新 ZIP 的 SHA-256 不匹配，已停止。")
    launcher = (args.launcher or (root / "启动工作台.cmd")).expanduser().resolve()
    if not _under(launcher, root):
        raise UpdateError("启动脚本必须位于工作台目录内。")

    with tempfile.TemporaryDirectory(prefix=".wb-update-", dir=root) as temp_name:
        temp_root = Path(temp_name)
        package = _safe_package_copy(package_path, temp_root)
        version, files = _read_package(package)
        current_version = "未记录"
        current_file = root / VERSION
        if current_file.is_file():
            try:
                current_version = str(json.loads(current_file.read_text(encoding="utf-8")).get("version") or current_version)
            except (OSError, ValueError, AttributeError):
                current_version = "未知"
        print(f"准备更新：{current_version} -> {version.get('version', '未知')}")
        print("只会替换白名单程序文件；数据、设置、密码和书架目录会保留。")
        if not args.yes:
            answer = input("输入 UPDATE 继续，其他输入取消：").strip()
            if answer != "UPDATE":
                print("已取消更新。")
                return 0

        pid = _listener(root, args.port)
        if pid is not None:
            print(f"已确认工作台监听属于当前目录，PID {pid}。")
        else:
            print("当前没有运行中的工作台，将在更新后启动。")

        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup_dir = root / "更新备份" / f"工作台-更新前-{stamp}"
        suffix = 2
        while backup_dir.exists():
            backup_dir = root / "更新备份" / f"工作台-更新前-{stamp}-{suffix}"
            suffix += 1
        backup_dir.mkdir(parents=True, exist_ok=False)
        old_files = []
        try:
            for rel in files:
                target = root / rel
                if target.exists():
                    if not target.is_file():
                        raise UpdateError(f"现有目标不是文件：{rel}")
                    backup = backup_dir / rel
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, backup)
                    old_files.append(rel)
            if pid is not None:
                _stop_listener(root, args.port, pid)
            for rel in files:
                source = package / rel
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                temp_target = target.with_name(target.name + f".update-{os.getpid()}")
                shutil.copy2(source, temp_target)
                os.replace(temp_target, target)
            _restart(root, launcher, args.port)
            print(f"更新完成。程序备份：{backup_dir}")
            return 0
        except Exception as error:
            print("更新失败，正在回滚程序文件。", file=sys.stderr)
            for rel in files:
                backup = backup_dir / rel
                target = root / rel
                try:
                    if backup.is_file():
                        shutil.copy2(backup, target)
                    elif rel not in old_files and target.exists():
                        target.unlink()
                except OSError:
                    pass
            try:
                if _listener(root, args.port) is None:
                    _restart(root, launcher, args.port)
            except Exception:
                pass
            if isinstance(error, UpdateError):
                print(str(error), file=sys.stderr)
            else:
                print("回滚时遇到文件错误，请使用程序备份恢复。", file=sys.stderr)
            return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except UpdateError as error:
        print(f"更新未执行：{error}", file=sys.stderr)
        raise SystemExit(1)
