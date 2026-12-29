"""Local workbench preferences, projects, capture inbox, and safe backups."""
from datetime import datetime
from pathlib import Path
import json
import re
import tempfile
import zipfile
import uuid


DEFAULT_TOPICS = [
    {"name": "AI 编程工具", "keywords": "OpenCode, Claude Code, Codex, Cursor, AI 编程", "newsLimit": 5},
    {"name": "大模型动态", "keywords": "GPT, DeepSeek, Gemini, Qwen, GLM, 大模型", "newsLimit": 5},
    {"name": "本地部署", "keywords": "Ollama, vLLM, llama.cpp, 本地部署, 量化, 显存", "newsLimit": 4},
    {"name": "开源项目", "keywords": "开源, GitHub, GitHub release, Python, 自动化", "newsLimit": 5},
    {"name": "无人机技术", "keywords": "PX4, ArduPilot, 无人机, 视觉定位, MAVLink", "newsLimit": 3},
]


def defaults():
    topics = []
    for index, item in enumerate(DEFAULT_TOPICS):
        topics.append({
            "id": uuid.uuid4().hex[:10], "name": item["name"], "enabled": True,
            "newsBuiltins": ["36kr", "ithome", "qbitai", "oschina", "sspai", "infoq"],
            "newsSources": "", "newsKeywords": item["keywords"], "newsExclude": "",
            "newsMatch": "any", "newsScope": "both", "newsDays": 7,
            "newsLimit": item["newsLimit"], "newsPerSource": 3,
            "newsAutoEnabled": True, "newsAutoTime": ["08:40", "08:50", "09:00", "09:10", "09:20"][index],
        })
    return {"projects": [], "captures": [], "quickLinks": [], "toolSnippets": [], "topics": topics,
            "focusSessions": [],
            "settings": {"tokenPeriod": "month", "monthlyBudget": 0, "modelRates": {}, "darkMode": False, "notifications": True}}


def load(path: Path):
    if not path.exists():
        value = {}
    else:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError
        except (OSError, ValueError, TypeError) as error:
            raise ValueError("工作台偏好文件损坏，请先从备份恢复：" + str(path.name)) from error
    base = defaults()
    for key in ("projects", "captures", "quickLinks", "focusSessions"):
        rows = value.get(key)
        if isinstance(rows, list):
            base[key] = [row for row in rows if isinstance(row, dict)][:5000]
    if isinstance(value.get("toolSnippets"), list):
        base["toolSnippets"] = [row for row in value["toolSnippets"] if isinstance(row, dict)][:200]
    if isinstance(value.get("topics"), list):
        base["topics"] = [row for row in value["topics"] if isinstance(row, dict)][:20]
    settings = value.get("settings")
    if isinstance(settings, dict):
        base["settings"].update(settings)
        if not isinstance(base["settings"].get("modelRates"), dict):
            base["settings"]["modelRates"] = {}
    return base


def save(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        json.dump(value, file, ensure_ascii=False, indent=2)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def safe_name(value):
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(value or "")))


def backup(root: Path, data_dir: Path, backup_dir: Path, settings_file: Path):
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = backup_dir / f"工作台-{stamp}-{uuid.uuid4().hex[:6]}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        if settings_file.exists():
            archive.write(settings_file, "settings.json")
        for filename in ("tokens.json", "news.json", "news_report.json", "schedule.json",
                         "ledger.json", "vault.json", "workbench.json"):
            item = data_dir / filename
            if item.is_file():
                archive.write(item, "数据/" + item.name)
    return {"name": path.name, "size": path.stat().st_size, "time": datetime.now().isoformat(timespec="seconds")}


def backups(backup_dir: Path):
    if not backup_dir.exists():
        return []
    rows = []
    for item in backup_dir.glob("工作台-*.zip"):
        try:
            rows.append({"name": item.name, "size": item.stat().st_size, "time": datetime.fromtimestamp(item.stat().st_mtime).isoformat(timespec="seconds")})
        except OSError:
            continue
    return sorted(rows, key=lambda row: row["time"], reverse=True)[:60]


def restore(root: Path, backup_dir: Path, name: str):
    if not safe_name(name.removesuffix(".zip").removeprefix("工作台-")) or not name.startswith("工作台-") or not name.endswith(".zip"):
        raise ValueError("备份文件名无效。")
    path = backup_dir / name
    if not path.is_file() or path.resolve().parent != backup_dir.resolve():
        raise ValueError("找不到所选备份。")
    with zipfile.ZipFile(path) as archive:
        allowed = {"settings.json"}
        allowed.update("数据/" + name for name in (
            "tokens.json", "news.json", "news_report.json", "schedule.json",
            "ledger.json", "vault.json", "workbench.json"))
        entries = [info for info in archive.infolist() if not info.is_dir()]
        if (not entries or len(entries) > 128 or sum(info.file_size for info in entries) > 80_000_000
                or any(info.filename not in allowed or info.file_size > 25_000_000 for info in entries)
                or len({info.filename for info in entries}) != len(entries)):
            raise ValueError("备份内容不符合工作台格式。")
        parsed = []
        for info in entries:
            content = archive.read(info)
            value = json.loads(content.decode("utf-8"))
            expected = list if info.filename.startswith("数据/") and info.filename.endswith(("news.json", "schedule.json", "ledger.json")) else dict
            if not isinstance(value, expected):
                raise ValueError("备份中的数据结构无效：" + info.filename)
            parsed.append((info.filename, content, value))
        staged, originals, installed = [], {}, []
        try:
            for filename, content, _value in parsed:
                target = root / filename
                originals[target] = target.read_bytes() if target.exists() else None
                target.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(mode="wb", dir=target.parent, delete=False) as file:
                    temp = Path(file.name)
                    file.write(content)
                staged.append((temp, target))
            for temp, target in staged:
                temp.replace(target)
                installed.append(target)
        except Exception:
            for target in reversed(installed):
                previous = originals[target]
                if previous is None:
                    target.unlink(missing_ok=True)
                else:
                    with tempfile.NamedTemporaryFile(mode="wb", dir=target.parent, delete=False) as file:
                        rollback = Path(file.name)
                        file.write(previous)
                    rollback.replace(target)
            raise
        finally:
            for temp, _target in staged:
                temp.unlink(missing_ok=True)
    return len(parsed)
