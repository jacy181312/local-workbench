"""工具区增能：代码片段/命令速查库持久化 API（独立附加模块）。

只读写 数据/workbench.json 中的新键 toolSnippets；读取整份 JSON 后仅更新该键并原子写回，
其他既有键内容保持原样。供 serve.py 在鉴权通过后分发调用。
"""
import json
import re
import secrets
import tempfile
import threading
from datetime import datetime
from pathlib import Path

import workbench_store

ROOT = Path(__file__).parent
FEATURE_FILE = ROOT / "数据" / "workbench.json"
API_PATH = "/api/tools/snippets"

_LOCK = threading.RLock()
MAX_ITEMS = 200
MAX_TITLE = 80
MAX_TAGS = 120
MAX_CONTENT = 4000
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


def set_lock(lock) -> None:
    """Share the workbench feature lock so snippet writes cannot race other settings."""
    global _LOCK
    if lock is None or not hasattr(lock, "__enter__") or not hasattr(lock, "__exit__"):
        raise TypeError("lock must be a context manager")
    _LOCK = lock


def _read_raw() -> dict:
    if not FEATURE_FILE.exists():
        return {}
    try:
        value = json.loads(FEATURE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as error:
        raise ValueError("工作台数据文件损坏，无法读取代码片段：" + str(error)) from error
    if not isinstance(value, dict):
        raise ValueError("工作台数据文件格式无效。")
    return value


def _write_raw(value: dict) -> None:
    """原子写回，风格与 workbench_store.save 一致。"""
    FEATURE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=FEATURE_FILE.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            json.dump(value, file, ensure_ascii=False, indent=2)
        except Exception:
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(FEATURE_FILE)
    finally:
        temp.unlink(missing_ok=True)


def _rows(value: dict) -> list:
    rows = value.get("toolSnippets")
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _sorted(rows: list) -> list:
    return sorted(rows, key=lambda r: (str(r.get("updated") or ""), str(r.get("created") or "")), reverse=True)


def _text(body: dict, key: str, max_len: int, required: bool = True) -> str:
    raw = body.get(key)
    if raw is None:
        raw = ""
    if not isinstance(raw, str):
        raise ValueError("字段 " + key + " 必须是文本。")
    value = raw.strip()
    if required and not value:
        raise ValueError({"title": "请填写标题。", "content": "请填写内容。", "id": "缺少条目 id。"}.get(key, "字段不能为空。"))
    if len(value) > max_len:
        raise ValueError("字段 " + key + " 不能超过 " + str(max_len) + " 个字符。")
    return value


def _tags(raw) -> str:
    if raw is None:
        return ""
    if isinstance(raw, list):
        if len(raw) > 8 or any(not isinstance(t, str) for t in raw):
            raise ValueError("标签格式无效。")
        parts = raw
    elif isinstance(raw, str):
        parts = re.split(r"[,，\s]+", raw.strip())
    else:
        raise ValueError("标签格式无效。")
    seen, out = set(), []
    for part in parts:
        tag = part.strip().lstrip("#")[:24]
        if not tag:
            continue
        key = tag.casefold()
        if key not in seen:
            seen.add(key)
            out.append(tag)
        if len(out) > 8:
            raise ValueError("最多 8 个标签。")
    result = ", ".join(out)
    if len(result) > MAX_TAGS:
        raise ValueError("标签总长度不能超过 " + str(MAX_TAGS) + " 个字符。")
    return result


def _check_id(raw) -> str:
    value = _text(raw, "id", 40, required=True) if isinstance(raw, dict) else str(raw or "").strip()
    if not _ID_RE.fullmatch(value):
        raise ValueError("条目 id 无效。")
    return value


def _list() -> dict:
    with _LOCK:
        return {"ok": True, "items": _sorted(_rows(_read_raw()))}


def _mutate(body: dict) -> tuple:
    if not isinstance(body, dict):
        return 400, {"ok": False, "error": "请求内容必须是 JSON 对象。"}
    action = str(body.get("action") or "").strip().lower()
    if action == "list":
        return 200, _list()
    if action not in ("add", "update", "delete"):
        return 400, {"ok": False, "error": "不支持的操作：" + (action or "空")}

    try:
        item_id = _check_id(body.get("id")) if action in ("update", "delete") else ""
        with _LOCK:
            value = _read_raw()
            rows = _rows(value)
            now = datetime.now().isoformat(timespec="seconds")

            if action == "add":
                row = {
                    "id": secrets.token_hex(6),
                    "title": _text(body, "title", MAX_TITLE),
                    "tags": _tags(body.get("tags")),
                    "content": _text(body, "content", MAX_CONTENT),
                    "created": now,
                    "updated": now,
                }
                if len(rows) >= MAX_ITEMS:
                    return 400, {"ok": False, "error": "最多保存 " + str(MAX_ITEMS) + " 条代码片段。"}
                rows.append(row)
            else:
                index = next((i for i, row in enumerate(rows) if row.get("id") == item_id), None)
                if index is None:
                    return 404, {"ok": False, "error": "没找到这条代码片段。"}
                if action == "delete":
                    rows.pop(index)
                    row = None
                else:
                    old = rows[index]
                    row = {
                        "id": item_id,
                        "title": _text(body, "title", MAX_TITLE) if "title" in body else str(old.get("title") or ""),
                        "tags": _tags(body["tags"]) if "tags" in body else str(old.get("tags") or ""),
                        "content": _text(body, "content", MAX_CONTENT) if "content" in body else str(old.get("content") or ""),
                        "created": str(old.get("created") or now),
                        "updated": now,
                    }
                    rows[index] = row
            value["toolSnippets"] = rows
            _write_raw(value)
            result = {"ok": True}
            if row is not None:
                result["item"] = row
            result["items"] = _sorted(rows)
            return 200, result
    except ValueError as error:
        return 400, {"ok": False, "error": str(error)}
    except OSError:
        return 500, {"ok": False, "error": "保存代码片段失败。"}


def handle_get(path: str, query=None):
    """返回 (status_code, dict) 或 None（表示不归本模块处理）。"""
    if str(path or "").split("?", 1)[0] != API_PATH:
        return None
    try:
        return 200, _list()
    except ValueError as error:
        return 500, {"ok": False, "error": str(error)}
    except OSError:
        return 500, {"ok": False, "error": "读取代码片段失败。"}


def handle_post(path: str, body: dict):
    """返回 (status_code, dict) 或 None（表示不归本模块处理）。"""
    if str(path or "").split("?", 1)[0] != API_PATH:
        return None
    return _mutate(body)
