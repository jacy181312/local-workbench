"""
纯网页工作台平台（独立运行，不依赖 Obsidian）
- GET  /                 -> index.html
- GET  /api/data           -> 概览/日程/Token/资讯/书架/最近下载
- POST /api/token/records/save   -> 保存/编辑统一来源 Token 记录
- POST /api/token/records/delete -> 删除手动/导入 Token 记录
- POST /api/token/records/import -> 批量导入 Claude/Codex 等记录
- GET  /api/token/sources        -> 来源目录与自动/手动状态
- POST /api/news/preview   -> 按草稿试抓，不保存
- POST /api/news/refresh   -> 按已保存规则抓取
- POST /api/news/settings  -> 保存抓取规则、来源和自动时间
- POST /api/news/read      -> 资讯标为已读
- POST /api/open/olib      -> 拉起 olib 桌面端

个人数据保存在 数据/，资讯规则保存在 settings.json。
用法: python serve.py [--port 8766]
"""
import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import tempfile
import shutil
import zipfile
import math
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import news_feed
import schedule_tools
import workbench_store
import workbench_usage
import tools_extra

try:
    from cryptography.fernet import Fernet, InvalidToken
    _HAS_CRYPTO = True
except Exception:  # 依赖缺失时不致命，初始化/解锁时返回明确提示
    Fernet = None
    InvalidToken = Exception
    _HAS_CRYPTO = False

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "数据"
PORT = 8766
for i, a in enumerate(sys.argv):
    if a == "--port" and i + 1 < len(sys.argv):
        PORT = int(sys.argv[i + 1])

TOKENS_FILE = DATA_DIR / "tokens.json"
NEWS_FILE = DATA_DIR / "news.json"
NEWS_REPORT_FILE = DATA_DIR / "news_report.json"
SCHEDULE_FILE = DATA_DIR / "schedule.json"
SETTINGS_FILE = ROOT / "settings.json"
AUTH_FILE = DATA_DIR / "auth.json"
VAULT_FILE = DATA_DIR / "vault.json"
FEATURE_FILE = DATA_DIR / "workbench.json"
BACKUP_DIR = DATA_DIR / "backups"
SESSION_COOKIE = "wb_session"
SESSIONS = set()
# 密钥库（独立第二层密码）运行期状态：派生密钥/会话 token 只在内存，重启即锁、绝不落盘
VAULT_SESSIONS = {}          # token -> {"key": bytes, "expires": float}
VAULT_FAILS = {"count": 0, "locked_until": 0.0}
VAULT_TTL = 300              # 无操作 5 分钟空闲自动锁定（秒）
VAULT_MAX_FAILS = 5          # 连续密码错误次数上限
VAULT_LOCK_SECONDS = 180     # 达到上限后临时锁定 3 分钟
VAULT_ITERATIONS = 240_000   # PBKDF2-SHA256 迭代次数
VAULT_VERIFIER = "wb-vault-verifier-v1"
_vault_state_lock = threading.Lock()
OLIB_EXE = Path.home() / "AppData" / "Local" / "Olib" / "olib-fluent.exe"
OLIB_APPDATA = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "com.shiyi0x7f.olibfluent"
OLIB_CONFIG = OLIB_APPDATA / "config.json"
OLIB_DB = OLIB_APPDATA / "olib_data.db"
DOWNLOAD_DIR = Path.home() / "Downloads"
BOOKS_DIR = Path(os.environ.get("WORKBENCH_BOOKS_DIR", str(ROOT / "books"))).expanduser()
CC_PROJECTS = Path.home() / ".commandcode" / "projects"
OLIB_DOMAINS = [
    "bookroom.lifestyle", "bibliotheca.world", "bibliotheca.study", "bibliotheca.lifestyle",
    "luto.top", "bibliotheca.life", "z-library.im", "9libmirror.tech", "bookorg.tech",
]
OLIB_COVER_DOMAINS = OLIB_DOMAINS + ["z-library.se", "olibai.11xy.cn"]

_book_dl_lock = threading.Lock()
_book_dl_inflight = set()
_cover_cache: dict[str, tuple[bytes, str]] = {}
_cover_cache_lock = threading.Lock()


def ensure_data() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for p, default in [(TOKENS_FILE, {}), (NEWS_FILE, []), (SCHEDULE_FILE, [])]:
        if not p.exists():
            p.write_text(json.dumps(default, ensure_ascii=False, indent=2), encoding="utf-8")
    if not FEATURE_FILE.exists():
        workbench_store.save(FEATURE_FILE, workbench_store.defaults())


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


# ---------- 访问密码（本机单人使用，可选开启） ----------
def _pbkdf(pw: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()


def load_auth() -> dict:
    return load_json(AUTH_FILE, {})


def save_auth(data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    AUTH_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def auth_enabled() -> bool:
    return bool(load_auth().get("hash"))


def set_password(pw: str) -> None:
    salt = secrets.token_hex(8)
    save_auth({"salt": salt, "hash": _pbkdf(pw, salt), "updated": datetime.now().isoformat(timespec="seconds")})


def check_password(pw: str) -> bool:
    a = load_auth()
    if not a.get("hash") or not a.get("salt"):
        return False
    return secrets.compare_digest(_pbkdf(pw, a["salt"]), a["hash"])


# ---------- 本地加密密钥库（独立于网站访问密码的第二层密码） ----------
def _vault_derive_key(password: str, salt: bytes, iterations: int) -> bytes:
    dk = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), salt, iterations, dklen=32)
    return base64.urlsafe_b64encode(dk)


def _vault_load() -> dict:
    return load_json(VAULT_FILE, {})


def _vault_save(data: dict) -> None:
    save_json(VAULT_FILE, data)
    # Windows 上 chmod 仅切换只读位、无法按用户收权；这里尽力而为，且不影响云盘同步目录。
    try:
        import stat as _stat
        os.chmod(VAULT_FILE, _stat.S_IREAD | _stat.S_IWRITE)
    except Exception:
        pass


def _vault_initialized(vf=None) -> bool:
    vf = _vault_load() if vf is None else vf
    return bool(vf.get("salt") and vf.get("verifier") and vf.get("ciphertext"))


def _vault_cleanup(now: float) -> None:
    expired = [t for t, s in VAULT_SESSIONS.items() if s.get("expires", 0) < now]
    for t in expired:
        VAULT_SESSIONS.pop(t, None)


def _vault_lookup(token: str, slide: bool = True):
    """返回 token 对应的派生密钥；无效/过期返回 None。slide=True 时续期空闲计时。"""
    if not token:
        return None
    now = time.time()
    with _vault_state_lock:
        s = VAULT_SESSIONS.get(token)
        if not s:
            return None
        if s.get("expires", 0) < now:
            VAULT_SESSIONS.pop(token, None)
            return None
        if slide:
            s["expires"] = now + VAULT_TTL
        return s.get("key")


def _vault_create_session(key: bytes) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    with _vault_state_lock:
        _vault_cleanup(now)
        VAULT_SESSIONS[token] = {"key": key, "expires": now + VAULT_TTL}
    return token


def _vault_drop_session(token: str) -> None:
    if not token:
        return
    with _vault_state_lock:
        VAULT_SESSIONS.pop(token, None)


def _vault_unlock_gate():
    """返回 (allowed, wait_seconds)；连续失败锁定期间 allowed=False。"""
    now = time.time()
    with _vault_state_lock:
        until = VAULT_FAILS.get("locked_until", 0.0)
        if until > now:
            return False, int(until - now) + 1
        if until:  # 锁定期已过，清零重新计数
            VAULT_FAILS["locked_until"] = 0.0
            VAULT_FAILS["count"] = 0
    return True, 0


def _vault_note_fail() -> int:
    """记录一次失败；达到上限触发短时锁定，返回锁定秒数（0 表示未触发）。"""
    with _vault_state_lock:
        VAULT_FAILS["count"] = VAULT_FAILS.get("count", 0) + 1
        if VAULT_FAILS["count"] >= VAULT_MAX_FAILS:
            VAULT_FAILS["locked_until"] = time.time() + VAULT_LOCK_SECONDS
            VAULT_FAILS["count"] = 0
            return VAULT_LOCK_SECONDS
    return 0


def _vault_note_success() -> None:
    with _vault_state_lock:
        VAULT_FAILS["count"] = 0
        VAULT_FAILS["locked_until"] = 0.0


def _vault_decrypt_entries(f, vf: dict) -> list:
    raw = f.decrypt((vf.get("ciphertext") or "").encode("utf-8"), ttl=None)
    entries = json.loads(raw.decode("utf-8"))
    return entries if isinstance(entries, list) else []


def vault_status(token: str) -> dict:
    vf = _vault_load()
    initialized = _vault_initialized(vf)
    locked = _vault_lookup(token, slide=False) is None
    return {"ok": True, "initialized": initialized, "locked": locked}


def vault_setup(password: str):
    if not _HAS_CRYPTO:
        return {"ok": False, "error": "服务器缺少 cryptography 库，可运行 pip install cryptography 后重试"}, 500
    vf = _vault_load()
    if _vault_initialized(vf):
        return {"ok": False, "error": "密钥库已经初始化，无需重复设置"}, 400
    pw = password or ""
    if len(pw) < 4:
        return {"ok": False, "error": "密钥库密码至少 4 位"}, 400
    salt = secrets.token_bytes(16)
    iterations = VAULT_ITERATIONS
    key = _vault_derive_key(pw, salt, iterations)
    f = Fernet(key)
    verifier = f.encrypt(VAULT_VERIFIER.encode("utf-8")).decode("utf-8")
    ciphertext = f.encrypt(json.dumps([], ensure_ascii=False).encode("utf-8")).decode("utf-8")
    now_iso = datetime.now().isoformat(timespec="seconds")
    data = {
        "version": 1,
        "kdf": "pbkdf2-sha256",
        "iterations": iterations,
        "salt": salt.hex(),
        "verifier": verifier,
        "ciphertext": ciphertext,
        "createdAt": now_iso,
        "updatedAt": now_iso,
    }
    _vault_save(data)
    token = _vault_create_session(key)
    return {"ok": True, "token": token, "initialized": True, "locked": False}, 200


def vault_unlock(password: str):
    if not _HAS_CRYPTO:
        return {"ok": False, "error": "服务器缺少 cryptography 库，可运行 pip install cryptography 后重试"}, 500
    allowed, wait = _vault_unlock_gate()
    if not allowed:
        return {"ok": False, "error": f"失败次数过多，请 {wait} 秒后再试", "retryAfter": wait}, 429
    vf = _vault_load()
    if not _vault_initialized(vf):
        return {"ok": False, "error": "密钥库尚未初始化"}, 400
    try:
        salt = bytes.fromhex(vf.get("salt") or "")
        iterations = int(vf.get("iterations") or VAULT_ITERATIONS)
        key = _vault_derive_key(password or "", salt, iterations)
        f = Fernet(key)
        check = f.decrypt((vf.get("verifier") or "").encode("utf-8"), ttl=None)
        if not secrets.compare_digest(check.decode("utf-8", "ignore"), VAULT_VERIFIER):
            raise InvalidToken("verifier mismatch")
        _vault_decrypt_entries(f, vf)  # 确认密文也能正常解开
    except InvalidToken:
        locked_for = _vault_note_fail()
        if locked_for:
            return {"ok": False, "error": f"连续失败过多，已临时锁定 {VAULT_LOCK_SECONDS // 60} 分钟", "retryAfter": VAULT_LOCK_SECONDS}, 429
        return {"ok": False, "error": "密钥库密码不对"}, 401
    except Exception:
        # 不回显内部细节，避免泄露文件/密码相关信息
        return {"ok": False, "error": "解锁失败，密钥库文件可能已损坏"}, 400
    _vault_note_success()
    token = _vault_create_session(key)
    return {"ok": True, "token": token, "locked": False}, 200


def vault_lock(token: str):
    _vault_drop_session(token)
    return {"ok": True, "locked": True}, 200


def vault_list(token: str):
    key = _vault_lookup(token, slide=True)
    if key is None:
        return {"ok": False, "error": "密钥库已锁定，请重新输入密码", "locked": True}, 401
    vf = _vault_load()
    if not _vault_initialized(vf):
        return {"ok": False, "error": "密钥库尚未初始化", "locked": True}, 400
    try:
        f = Fernet(key)
        entries = _vault_decrypt_entries(f, vf)
    except InvalidToken:
        _vault_drop_session(token)
        return {"ok": False, "error": "解密失败，请重新解锁", "locked": True}, 401
    except Exception:
        return {"ok": False, "error": "读取密钥库失败"}, 500
    return {"ok": True, "entries": entries}, 200


def vault_entry_save(token: str, entry: dict):
    key = _vault_lookup(token, slide=True)
    if key is None:
        return {"ok": False, "error": "密钥库已锁定，请重新输入密码", "locked": True}, 401
    if not isinstance(entry, dict):
        return {"ok": False, "error": "条目格式不正确"}, 400
    name = (entry.get("name") or "").strip()
    if not name:
        return {"ok": False, "error": "请填写名称"}, 400
    kind = ((entry.get("kind") or "其他").strip()[:40]) or "其他"
    note = (entry.get("note") or "").strip()[:500]
    secret = entry.get("secret")
    secret = "" if secret is None else str(secret)
    eid = (entry.get("id") or "").strip()
    now_iso = datetime.now().isoformat(timespec="seconds")
    with _vault_state_lock:
        vf = _vault_load()
        if not _vault_initialized(vf):
            return {"ok": False, "error": "密钥库尚未初始化", "locked": True}, 400
        try:
            f = Fernet(key)
            entries = _vault_decrypt_entries(f, vf)
        except Exception:
            return {"ok": False, "error": "解密失败，请重新解锁", "locked": True}, 401
        saved = None
        found = False
        for i, e in enumerate(entries):
            if eid and e.get("id") == eid:
                found = True
                # 编辑时若密钥留空，保留原密钥，避免被遮罩占位符/空值覆盖
                final_secret = secret if secret else str(e.get("secret", ""))
                updated = {
                    **e,
                    "name": name[:80],
                    "kind": kind,
                    "secret": final_secret,
                    "note": note,
                    "updatedAt": now_iso,
                }
                updated["id"] = e.get("id") or eid
                updated["createdAt"] = e.get("createdAt") or now_iso
                entries[i] = updated
                saved = updated
                break
        if not found:
            if not secret:
                return {"ok": False, "error": "请填写密钥内容"}, 400
            import uuid
            new_id = eid or uuid.uuid4().hex[:10]
            new_entry = {
                "id": new_id,
                "name": name[:80],
                "kind": kind,
                "secret": secret,
                "note": note,
                "createdAt": now_iso,
                "updatedAt": now_iso,
            }
            entries.append(new_entry)
            saved = new_entry
        try:
            vf["ciphertext"] = f.encrypt(json.dumps(entries, ensure_ascii=False).encode("utf-8")).decode("utf-8")
            vf["updatedAt"] = now_iso
            _vault_save(vf)
        except Exception:
            return {"ok": False, "error": "保存失败，请重试"}, 500
    return {"ok": True, "entry": saved}, 200


def vault_entry_delete(token: str, eid: str):
    key = _vault_lookup(token, slide=True)
    if key is None:
        return {"ok": False, "error": "密钥库已锁定，请重新输入密码", "locked": True}, 401
    eid = (eid or "").strip()
    if not eid:
        return {"ok": False, "error": "缺少条目 id"}, 400
    now_iso = datetime.now().isoformat(timespec="seconds")
    with _vault_state_lock:
        vf = _vault_load()
        if not _vault_initialized(vf):
            return {"ok": False, "error": "密钥库尚未初始化", "locked": True}, 400
        try:
            f = Fernet(key)
            entries = _vault_decrypt_entries(f, vf)
        except Exception:
            return {"ok": False, "error": "解密失败，请重新解锁", "locked": True}, 401
        before = len(entries)
        entries = [e for e in entries if e.get("id") != eid]
        if len(entries) == before:
            return {"ok": False, "error": "没找到这条记录"}, 404
        try:
            vf["ciphertext"] = f.encrypt(json.dumps(entries, ensure_ascii=False).encode("utf-8")).decode("utf-8")
            vf["updatedAt"] = now_iso
            _vault_save(vf)
        except Exception:
            return {"ok": False, "error": "删除失败，请重试"}, 500
    return {"ok": True}, 200


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_schedule() -> list:
    return load_json(SCHEDULE_FILE, [])


def save_schedule(items: list) -> None:
    save_json(SCHEDULE_FILE, items)


def schedule_conflicts(items: list, candidate: dict) -> list:
    day = candidate.get("date") or ""
    start = schedule_tools.time_minutes(candidate.get("start"))
    end = schedule_tools.time_minutes(candidate.get("end"))
    if end is None and start is not None:
        try:
            duration = max(15, min(240, int(candidate.get("estimate") or 30)))
            end = start + duration
        except (TypeError, ValueError):
            end = None
    if not day or start is None or end is None or end <= start:
        return []
    conflicts = []
    for event in items:
        if event.get("id") == candidate.get("id") or not schedule_tools.occurrence(event, day):
            continue
        if schedule_tools.done_on(event, day):
            continue
        other_start = schedule_tools.time_minutes(event.get("start"))
        other_end = schedule_tools.time_minutes(event.get("end"))
        if other_end is None and other_start is not None:
            try:
                duration = max(15, min(240, int(event.get("estimate") or 30)))
                other_end = other_start + duration
            except (TypeError, ValueError):
                other_end = None
        if other_start is not None and other_end is not None and start < other_end and other_start < end:
            conflicts.append({"id": event.get("id"), "title": event.get("title", ""), "start": event.get("start", ""), "end": event.get("end", "")})
    return conflicts


def week_days(today_str: str) -> list:
    """本周一到周日日期列表。"""
    from datetime import timedelta
    d = date.fromisoformat(today_str)
    monday = d - timedelta(days=d.weekday())
    return [(monday + timedelta(days=i)).isoformat() for i in range(7)]


def _days_until_annual(date_str: str, today_str: str) -> int | None:
    """距离下一个周年日还有几天（含今天=0）。"""
    try:
        base = date.fromisoformat(date_str)
        today = date.fromisoformat(today_str)
    except Exception:
        return None
    # 今年的周年日
    for year in (today.year, today.year + 1):
        try:
            ann = base.replace(year=year)
        except ValueError:
            # 2/29
            ann = date(year, 2, 28)
        if ann >= today:
            return (ann - today).days
    return None


def schedule_view() -> dict:
    """个人日程：逐日展开重复任务，并保留原始项目供编辑。"""
    today_str = date.today().isoformat()
    items = load_schedule()
    days = week_days(today_str)
    def on_day(day):
        rows = []
        for event in items:
            row = schedule_tools.occurrence_item(event, day)
            if row:
                row["date"] = day
                rows.append(row)
        return sorted(rows, key=lambda x: (x.get("start") or "99:99", x.get("title") or ""))
    week = []
    for ds in days:
        week.append({"date": ds, "events": on_day(ds)})
    today_events = on_day(today_str)
    # 未来3天（含今天）未完成提醒
    from datetime import timedelta
    soon_dates = {(date.fromisoformat(today_str) + timedelta(days=i)).isoformat() for i in range(4)}
    soon = [event for ds in sorted(soon_dates) for event in on_day(ds) if not event.get("done")]
    soon.sort(key=lambda x: (x.get("date") or "", x.get("start") or "99:99"))
    prio_rank = {"high": 0, "mid": 1, "low": 2}
    backlog = [e for e in items if not e.get("date")]
    backlog.sort(key=lambda x: (prio_rank.get(x.get("priority"), 1), x.get("title") or ""))
    # 纪念日：repeat=yearly 或 kind=anniversary
    anniversaries = []
    for e in items:
        if e.get("repeat") == "yearly" or e.get("kind") == "anniversary":
            du = _days_until_annual(e.get("date") or "", today_str)
            if du is None:
                continue
            base = e.get("date") or ""
            try:
                b = date.fromisoformat(base)
                years = date.fromisoformat(today_str).year - b.year
                # 如果今年周年日还没到，已过年数按今年算；刚好今天也算今年
                ann_this = b.replace(year=date.fromisoformat(today_str).year)
            except Exception:
                years = 0
                ann_this = None
            # 如果今年的还没过（du>0 且不是今天），显示的是"第N个周年"=今年-基准年
            # 若今天之后今年那次还没到，years 就是今年-base.year；到了就是也是
            if du > 0:
                try:
                    b = date.fromisoformat(base)
                    # next occurrence year
                    next_year = date.fromisoformat(today_str).year if (b.replace(year=date.fromisoformat(today_str).year) >= date.fromisoformat(today_str)) else date.fromisoformat(today_str).year + 1
                    years = next_year - b.year
                except Exception:
                    pass
            anniversaries.append({
                "id": e.get("id"), "title": e.get("title"), "date": base,
                "daysUntil": du, "years": years, "note": e.get("note", ""),
            })
    anniversaries.sort(key=lambda x: x["daysUntil"])
    overdue = schedule_tools.overdue_occurrences(items, today_str)
    for event in overdue:
        event["date"] = event.get("occurrenceDate") or event.get("date")
    return {"today": today_str, "week": week, "todayEvents": today_events, "soon": soon,
            "total": len(items), "all": items, "backlog": backlog,
            "anniversaries": anniversaries, "overdue": overdue,
            "todayOpen": sum(1 for event in today_events if not event.get("done")),
            "overdueCount": len(overdue), "overdueHigh": sum(1 for e in overdue if e.get("priority") == "high")}


def load_tokens() -> dict:
    return load_json(TOKENS_FILE, {})


def _cc_usage_scan() -> dict:
    """聚合 Command Code 全部会话的 usage，按本地日期汇总。
    返回 {date: {tin, tout, cacheR, cacheW, cost, n, fresh, total, byModel}}，
    fresh = (tin-cacheR)+tout 为真实新增，total = tin+tout 为总吞吐（含缓存重复读）。
    byModel: {model: {tin,tout,cacheR,n,fresh}} 供按模型分行显示。"""
    from collections import defaultdict
    out = defaultdict(lambda: {"tin": 0, "tout": 0, "cacheR": 0, "cacheW": 0, "cost": 0.0, "n": 0,
                                "byModel": defaultdict(lambda: {"tin": 0, "tout": 0, "cacheR": 0, "cacheW": 0, "cost": 0.0, "n": 0})})
    if not CC_PROJECTS.exists():
        return {}
    files = [f for f in CC_PROJECTS.rglob("*.jsonl") if ".checkpoints." not in f.name and ".prompts." not in f.name]
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            u = obj.get("usage")
            if not isinstance(u, dict):
                continue
            ts = obj.get("timestamp") or ""
            try:
                dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                local_date = dt.astimezone().strftime("%Y-%m-%d")
            except Exception:
                continue
            model = obj.get("model") or "unknown"
            a = out[local_date]
            b = a["byModel"][(obj.get("provider") or "") + "\x1f" + model]
            tin = int(u.get("inputTokens") or 0); tout = int(u.get("outputTokens") or 0); cr = int(u.get("cacheReadTokens") or 0)
            a["tin"] += tin; a["tout"] += tout; a["cacheR"] += cr
            cw = int(u.get("cacheWriteTokens") or 0)
            b["tin"] += tin; b["tout"] += tout; b["cacheR"] += cr; b["cacheW"] += cw; b["n"] += 1
            a["cacheW"] += cw
            try:
                cost = float(u.get("costUsd") or 0)
                a["cost"] += cost
                b["cost"] += cost
            except Exception:
                pass
            a["n"] += 1
    result = {}
    for d, v in out.items():
        v["fresh"] = max(0, v["tin"] - v["cacheR"]) + v["tout"]
        v["total"] = v["tin"] + v["tout"]
        bm = {}
        for m, b in v["byModel"].items():
            bm[m] = {**dict(b), "provider": m.split("\x1f", 1)[0], "model": m.split("\x1f", 1)[-1],
                     "fresh": max(0, b["tin"] - b["cacheR"]) + b["tout"]}
        result[d] = {**{k: vv for k, vv in v.items() if k != "byModel"}, "byModel": bm}
    return result


_cc_cache = {"at": 0.0, "data": None}
_cc_cache_lock = threading.Lock()


def cc_usage_by_day() -> dict:
    with _cc_cache_lock:
        if _cc_cache["data"] is None or time.monotonic() - _cc_cache["at"] >= 60:
            _cc_cache.update(at=time.monotonic(), data=_cc_usage_scan())
        return _cc_cache["data"]


_oc_cache = {"at": 0, "data": None}


_oc_lock = threading.Lock()
_oc_refreshing = {"on": False}
_OC_EMPTY = {"available": False, "byModel": {}, "todayFresh": 0, "monthFresh": 0, "sessions": 0, "prompts": 0}


def _oc_fetch(days: int = 14) -> dict:
    empty = dict(_OC_EMPTY, byModel={})
    raw = workbench_usage.get()
    if not raw.get("available"):
        return empty
    cutoff = date.today().isoformat() if days <= 0 else (date.today() - __import__("datetime").timedelta(days=days - 1)).isoformat()
    selected = [row for row in raw.get("days", []) if row.get("date", "") >= cutoff]
    by_model = {}
    for row in selected:
        for model_key, values in row.get("byModel", {}).items():
            model = values.get("model") or model_key.split("\x1f", 1)[-1]
            provider = values.get("provider") or ""
            out = by_model.setdefault(model_key, {"model": model, "tin": 0, "tout": 0, "cacheR": 0, "cacheW": 0, "fresh": 0, "n": 0, "provider": provider, "cost": 0.0})
            for key in ("tin", "tout", "cacheR", "cacheW", "fresh", "cost"):
                out[key] += values.get(key, 0)
            out["n"] += values.get("turns", 0)
    return {"available": True, "byModel": by_model, "todayFresh": raw.get("todayFresh", 0),
            "monthFresh": raw.get("monthFresh", 0), "monthCost": raw.get("monthCost", 0),
            "sessions": raw.get("sessions", 0), "prompts": sum(v["n"] for v in by_model.values()),
            "days": days, "daily": selected, "error": raw.get("error", "")}


def _oc_worker(days: int) -> None:
    try:
        out = _oc_fetch(days)
        _oc_cache["at"] = time.time()
        _oc_cache["data"] = out
    except Exception:
        pass
    finally:
        _oc_refreshing["on"] = False


def oc_usage(days: int = 14) -> dict:
    """立即返回缓存；过期就在后台线程刷新，不让页面请求卡住。"""
    with _oc_lock:
        cached = _oc_cache["data"]
        stale = cached is None or time.time() - _oc_cache["at"] > 60
        if stale and not _oc_refreshing["on"]:
            _oc_refreshing["on"] = True
            threading.Thread(target=_oc_worker, args=(days,), daemon=True).start()
    return cached or dict(_OC_EMPTY, byModel={})


LEDGER_FILE = DATA_DIR / "ledger.json"
_ledger_lock = threading.RLock()


# Token 来源目录是统一入口的协议层。自动来源只读本机聚合器，不写入
# ledger.json；Claude/Codex 等没有可靠本地 reader 的来源只能通过手动或导入
# API 写入记录。新增自动适配器时，先在这里声明，再在 collect() 中接入其
# 规范化的逐日/逐模型行，避免把同一用量再落一份账。
TOKEN_RECORD_SCHEMA = 2
TOKEN_SOURCE_DEFS = (
    {
        "id": "command_code", "label": "Command Code", "mode": "auto",
        "reader": "cc_usage_by_day", "recordable": False,
        "description": "现有本地会话扫描器自动聚合。",
    },
    {
        "id": "opencode", "label": "OpenCode", "mode": "auto",
        "reader": "workbench_usage.get", "recordable": False,
        "description": "只读 OpenCode 数据库中的 Token 聚合，不保存提示词或自动快照。",
    },
    {
        "id": "claude", "label": "Claude", "mode": "manual/import",
        "reader": "future adapter", "recordable": True,
        "description": "暂无可靠本地 reader，只接受手动记录或 JSON 导入。",
    },
    {
        "id": "codex", "label": "Codex", "mode": "manual/import",
        "reader": "future adapter", "recordable": True,
        "description": "暂无可靠本地 reader，只接受手动记录或 JSON 导入。",
    },
    {
        "id": "other", "label": "其他", "mode": "manual/import",
        "reader": "manual", "recordable": True,
        "description": "没有专用 reader 的平台，用手动记录或导入。",
    },
)
TOKEN_SOURCE_BY_ID = {item["id"]: item for item in TOKEN_SOURCE_DEFS}
TOKEN_SOURCE_ALIASES = {
    "command code": "command_code", "commandcode": "command_code", "cc": "command_code",
    "opencode": "opencode", "open code": "opencode",
    "claude": "claude", "anthropic": "claude", "claude code": "claude",
    "codex": "codex", "openai codex": "codex",
    "other": "other", "其他": "other", "手动记录": "other",
}
TOKEN_AUTO_SOURCE_IDS = frozenset(item["id"] for item in TOKEN_SOURCE_DEFS if item["mode"] == "auto")
TOKEN_ADAPTER_GUIDE = [
    "适配器只应返回内存中的逐日/逐模型聚合行，不要写入 ledger.json。",
    "新增来源先分配 sourceId，并声明 mode=auto 或 manual/import。",
    "自动适配器必须提供 date、provider、model、tin、tout、cacheR、cacheW、fresh、cost、turns。",
    "没有可靠本地数据时使用 /api/token/records/save 或 /api/token/records/import，不能猜测用量。",
]
MAX_BOOK_DOWNLOAD_BYTES = 512 * 1024 * 1024


def token_source_catalog(cc=None, oc=None) -> list:
    """返回可供前端展示和未来适配器扩展的来源目录，不包含任何会话正文。"""
    cc_available = bool(cc)
    oc_available = bool(oc and oc.get("available"))
    available = {"command_code": cc_available, "opencode": oc_available,
                 "claude": True, "codex": True, "other": True}
    rows = []
    for item in TOKEN_SOURCE_DEFS:
        row = {**item, "available": available.get(item["id"], False)}
        if item["id"] == "opencode" and not row["available"]:
            row["status"] = "未检测到本机自动数据"
        elif item["mode"] == "auto":
            row["status"] = "自动只读"
        else:
            row["status"] = "可手动 / 导入"
        rows.append(row)
    return rows


def _token_source_id(value) -> str:
    text = str(value or "").strip()
    key = text.casefold()
    if key in TOKEN_SOURCE_ALIASES:
        return TOKEN_SOURCE_ALIASES[key]
    # 兼容旧页面的“（补充）”选项；OpenCode/Command Code 仍然是自动来源，
    # 不能借这个旧入口落一份会和 reader 重复的手工账。
    if key.startswith("opencode"):
        return "opencode"
    if key.startswith("command code") or key.startswith("commandcode"):
        return "command_code"
    if text in TOKEN_SOURCE_BY_ID:
        return text
    return "other"


def _token_int(value, label: str, *, default: int = 0) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError(label + "必须是非负整数。")
    try:
        number = int(str(value).strip(), 10)
    except (TypeError, ValueError):
        raise ValueError(label + "必须是非负整数。")
    if number < 0 or number > 10 ** 15:
        raise ValueError(label + "超出允许范围。")
    return number


def _token_cost(value, *, default=""):
    if value is None or value == "":
        return default
    try:
        amount = float(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError("费用必须是非负数字。")
    if not math.isfinite(amount) or amount < 0 or amount > 1_000_000_000:
        raise ValueError("费用必须是有限的非负数字。")
    return round(amount, 8)


def _token_record_id(raw: dict) -> str:
    value = str(raw.get("id") or "").strip()
    if value:
        return value[:40]
    # 老记录没有 id 时使用内容哈希，避免每次 collect() 都产生新 id。
    stable = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "legacy-" + hashlib.sha1(stable.encode("utf-8")).hexdigest()[:16]


def _normalise_token_record(raw: dict, *, mode_default="manual"):
    if not isinstance(raw, dict):
        return None
    source_value = raw.get("sourceId") or raw.get("source") or raw.get("platform")
    source_id = _token_source_id(source_value)
    source_def = TOKEN_SOURCE_BY_ID[source_id]
    dstr = str(raw.get("date") or "").strip()
    if not schedule_tools.date_value(dstr):
        return None
    try:
        tin = _token_int(raw.get("tokenIn"), "输入 Token")
        tout = _token_int(raw.get("tokenOut"), "输出 Token")
        cache_read = _token_int(raw.get("cacheR"), "缓存读 Token")
        cache_write = _token_int(raw.get("cacheW"), "缓存写 Token")
    except ValueError:
        return None
    platform = " ".join(str(raw.get("platform") or source_def["label"]).split())[:40] or source_def["label"]
    source_name = source_def["label"] if source_id != "other" else platform
    mode = str(raw.get("sourceMode") or raw.get("mode") or mode_default).strip().lower()
    if mode not in ("manual", "import", "auto"):
        mode = mode_default if mode_default in ("manual", "import", "auto") else "manual"
    try:
        cost = _token_cost(raw.get("cost"), default="")
    except ValueError:
        cost = ""
    fresh = max(0, tin - cache_read) + tout
    now = datetime.now().isoformat(timespec="seconds")
    created = str(raw.get("createdAt") or raw.get("created") or now)[:40]
    updated = str(raw.get("updatedAt") or created)[:40]
    return {
        "schemaVersion": TOKEN_RECORD_SCHEMA,
        "id": _token_record_id(raw),
        "date": dstr,
        "sourceId": source_id,
        "sourceName": source_name,
        "sourceMode": mode,
        # These legacy aliases are intentionally retained for older callers.
        "platform": platform,
        "model": " ".join(str(raw.get("model") or "").split())[:120],
        "provider": " ".join(str(raw.get("provider") or "").split())[:120],
        "tokenIn": tin,
        "tokenOut": tout,
        "cacheR": cache_read,
        "cacheW": cache_write,
        "fresh": fresh,
        "tokensTotal": fresh,
        "cost": cost,
        "externalId": " ".join(str(raw.get("externalId") or raw.get("importId") or "").split())[:160],
        "note": " ".join(str(raw.get("note") or "").split())[:500],
        "createdAt": created,
        "updatedAt": updated,
    }


def load_ledger() -> list:
    """Read the unified record array, accepting the old ledger row shape."""
    with _ledger_lock:
        raw = load_json(LEDGER_FILE, [])
        if isinstance(raw, dict) and isinstance(raw.get("records"), list):
            raw = raw["records"]
        if not isinstance(raw, list):
            return []
        return [row for item in raw if (row := _normalise_token_record(item)) is not None]


def save_ledger(items: list) -> None:
    with _ledger_lock:
        rows = [_normalise_token_record(item) for item in items if isinstance(item, dict)]
        save_json(LEDGER_FILE, [row for row in rows if row is not None][:5000])


def _token_record_from_payload(payload: dict, *, existing=None, mode="manual") -> dict:
    if not isinstance(payload, dict):
        raise ValueError("记录格式不正确。")
    source_value = payload.get("sourceId") or payload.get("platform")
    if not source_value and existing:
        source_value = existing.get("sourceId") or existing.get("platform")
    source_id = _token_source_id(source_value)
    source_def = TOKEN_SOURCE_BY_ID[source_id]
    if source_id in TOKEN_AUTO_SOURCE_IDS:
        raise ValueError(f"{source_def['label']} 已有只读自动 reader，不能再写入手动记录；请使用自动聚合结果。")
    dstr = str(payload.get("date") or (existing or {}).get("date") or date.today().isoformat()).strip()
    if not schedule_tools.date_value(dstr):
        raise ValueError("日期必须是 YYYY-MM-DD。")
    model = " ".join(str(payload.get("model") if "model" in payload else (existing or {}).get("model") or "").split())[:120]
    if not model:
        raise ValueError("模型不能为空。")
    provider = " ".join(str(payload.get("provider") if "provider" in payload else (existing or {}).get("provider") or "").split())[:120]
    tin = _token_int(payload.get("tokenIn") if "tokenIn" in payload else (existing or {}).get("tokenIn"), "输入 Token")
    tout = _token_int(payload.get("tokenOut") if "tokenOut" in payload else (existing or {}).get("tokenOut"), "输出 Token")
    cache_read = _token_int(payload.get("cacheR") if "cacheR" in payload else (existing or {}).get("cacheR"), "缓存读 Token")
    cache_write = _token_int(payload.get("cacheW") if "cacheW" in payload else (existing or {}).get("cacheW"), "缓存写 Token")
    if tin + tout + cache_read + cache_write <= 0:
        raise ValueError("至少填写一项大于 0 的 Token 数量。")
    cost_value = payload.get("cost") if "cost" in payload else (existing or {}).get("cost", "")
    cost = _token_cost(cost_value, default="")
    source_mode = str(payload.get("sourceMode") or payload.get("mode") or (existing or {}).get("sourceMode") or mode).strip().lower()
    if source_mode not in ("manual", "import"):
        source_mode = mode if mode in ("manual", "import") else "manual"
    now = datetime.now().isoformat(timespec="seconds")
    source_name = source_def["label"] if source_id != "other" else (str(payload.get("platform") or "其他").strip()[:40] or "其他")
    return {
        "schemaVersion": TOKEN_RECORD_SCHEMA,
        "id": str(payload.get("id") or (existing or {}).get("id") or secrets.token_hex(8))[:40],
        "date": dstr, "sourceId": source_id, "sourceName": source_name, "sourceMode": source_mode,
        "platform": source_name, "model": model, "provider": provider,
        "tokenIn": tin, "tokenOut": tout, "cacheR": cache_read, "cacheW": cache_write,
        "fresh": max(0, tin - cache_read) + tout,
        "tokensTotal": max(0, tin - cache_read) + tout,
        "cost": cost,
        "externalId": " ".join(str(payload.get("externalId") if "externalId" in payload else (existing or {}).get("externalId") or "").split())[:160],
        "note": " ".join(str(payload.get("note") if "note" in payload else (existing or {}).get("note") or "").split())[:500],
        "createdAt": str((existing or {}).get("createdAt") or now)[:40],
        "updatedAt": now,
    }


def save_token_record(payload: dict, *, mode="manual") -> tuple[dict, list]:
    with _ledger_lock:
        items = load_ledger()
        record_id = str(payload.get("id") or "").strip() if isinstance(payload, dict) else ""
        existing = next((row for row in items if record_id and row.get("id") == record_id), None)
        record = _token_record_from_payload(payload, existing=existing, mode=mode)
        if existing:
            items[items.index(existing)] = record
        else:
            items.append(record)
        save_ledger(items)
        return record, load_ledger()


def delete_token_record(record_id: str) -> list:
    with _ledger_lock:
        record_id = str(record_id or "").strip()
        if not record_id:
            raise ValueError("缺少记录 id。")
        items = load_ledger()
        kept = [row for row in items if row.get("id") != record_id]
        if len(kept) == len(items):
            raise ValueError("没找到这条 Token 记录。")
        save_ledger(kept)
        return load_ledger()


def import_token_records(payload: dict) -> tuple[list, int, int]:
    with _ledger_lock:
        raw_rows = payload.get("records") if isinstance(payload, dict) else None
        if not isinstance(raw_rows, list) or not raw_rows or len(raw_rows) > 500:
            raise ValueError("导入内容须是 1–500 条 records 数组。")
        items = load_ledger()
        by_external = {(row.get("sourceId"), row.get("externalId")): row for row in items if row.get("externalId")}
        added = updated = 0
        for index, raw in enumerate(raw_rows):
            if not isinstance(raw, dict):
                raise ValueError(f"第 {index + 1} 条记录格式不正确。")
            source_id = _token_source_id(raw.get("sourceId") or raw.get("platform"))
            external_id = " ".join(str(raw.get("externalId") or raw.get("importId") or "").split())[:160]
            existing = by_external.get((source_id, external_id)) if external_id else None
            try:
                record = _token_record_from_payload({**raw, "externalId": external_id}, existing=existing, mode="import")
            except ValueError as error:
                raise ValueError(f"第 {index + 1} 条记录：{error}") from error
            if existing:
                items[items.index(existing)] = record
                by_external[(source_id, external_id)] = record
                updated += 1
            else:
                items.append(record)
                if external_id:
                    by_external[(source_id, external_id)] = record
                added += 1
        save_ledger(items)
        return load_ledger(), added, updated


def _olib_cfg() -> dict:
    try:
        return json.loads(OLIB_CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _olib_user() -> tuple[str, str]:
    """从 olib 本地登录态取 (remix_user_id, remix_user_key)。不把值暴露给前端。"""
    cfg = _olib_cfg()
    email = (cfg.get("user_email") or "").strip()
    if not email or not OLIB_DB.exists():
        return "", ""
    try:
        con = sqlite3.connect(str(OLIB_DB))
        con.row_factory = sqlite3.Row
        row = con.execute(
            "select remix_user_id, remix_user_key from users where email=?",
            (email,),
        ).fetchone()
        con.close()
        if not row:
            return "", ""
        return str(row["remix_user_id"] or ""), str(row["remix_user_key"] or "")
    except Exception:
        return "", ""


def _olib_download_dir() -> Path:
    cfg = _olib_cfg()
    p = (cfg.get("download_folder") or "").strip()
    if p:
        try:
            return Path(p)
        except Exception:
            pass
    return BOOKS_DIR


def _olib_download_url(raw_url: str) -> str:
    """Validate the URL returned by olib before making the second request."""
    try:
        parsed = urllib.parse.urlparse(str(raw_url or "").strip())
        host = (parsed.hostname or "").casefold().rstrip(".")
        if parsed.scheme.casefold() != "https" or not host or parsed.username or parsed.password:
            raise ValueError
        if not any(host == domain or host.endswith("." + domain) for domain in OLIB_DOMAINS):
            raise ValueError
        if parsed.port not in (None, 443):
            raise ValueError
        return parsed.geturl()
    except (TypeError, ValueError):
        raise ValueError("下载链接未通过安全校验。")


def _olib_cover_url(raw_url: str, domain: str = "") -> str:
    """只接受 olib 镜像/封面域名的 https 图片地址，相对路径按响应域名补齐。"""
    value = str(raw_url or "").strip()
    if not value:
        return ""
    if value.startswith("//"):
        value = "https:" + value
    elif value.startswith("/"):
        if domain not in OLIB_COVER_DOMAINS:
            return ""
        value = "https://" + domain + value
    try:
        parsed = urllib.parse.urlparse(value)
        host = (parsed.hostname or "").casefold().rstrip(".")
        if parsed.scheme.casefold() != "https" or not host or parsed.username or parsed.password:
            return ""
        if not any(host == d or host.endswith("." + d) for d in OLIB_COVER_DOMAINS):
            return ""
        if parsed.port not in (None, 443):
            return ""
        return parsed.geturl()
    except (TypeError, ValueError):
        return ""


def _olib_cover_proxy(raw_url: str, domain: str = "") -> str:
    url = _olib_cover_url(raw_url, domain)
    return "/api/book/cover?url=" + urllib.parse.quote(url, safe="") if url else ""


def _olib_quota() -> dict | None:
    """只读今天的下载额度（不读取或返回账号标识与密钥）。"""
    cfg = _olib_cfg()
    email = (cfg.get("user_email") or "").strip()
    if not email or not OLIB_DB.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{OLIB_DB}?mode=ro", uri=True)
        row = con.execute(
            "select downloads_today, downloads_limit, last_active from users where email=?",
            (email,),
        ).fetchone()
        if not row:
            con.close()
            return None
        used, limit, last_active = int(row[0] or 0), int(row[1] or 0), str(row[2] or "")
        today = date.today().isoformat()
        if not str(last_active).startswith(today):
            used = 0
        recorded = con.execute(
            "select count(distinct book_id) from download_records where downloaded_at >= ?",
            (today,),
        ).fetchone()
        con.close()
        if recorded and recorded[0]:
            used = max(used, int(recorded[0]))
        if limit <= 0:
            return {"available": False, "limit": 0, "used": used, "remaining": 0, "today": today}
        return {"available": True, "limit": limit, "used": used, "remaining": max(0, limit - used), "today": today}
    except Exception:
        return None


def _olib_cover_map() -> dict[str, str]:
    """从 olib 本地下载/收藏记录按书名建立封面代理路径索引。"""
    if not OLIB_DB.exists():
        return {}
    try:
        con = sqlite3.connect(f"file:{OLIB_DB}?mode=ro", uri=True)
        rows = []
        for table in ("download_records", "favorites"):
            try:
                rows.extend(con.execute(f"select title, cover from {table} where cover is not null and cover != ''").fetchall())
            except sqlite3.Error:
                continue
        con.close()
        out = {}
        for title, cover in rows:
            proxy = _olib_cover_proxy(cover)
            if proxy and title:
                out.setdefault(" ".join(str(title).split()).casefold(), proxy)
        return out
    except Exception:
        return {}


def _fetch_olib_cover(url: str) -> tuple[bytes, str]:
    with _cover_cache_lock:
        cached = _cover_cache.get(url)
        if cached:
            return cached
    class _SafeRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not _olib_cover_url(newurl):
                raise urllib.error.HTTPError(req.full_url, code, "封面重定向未通过安全校验", headers, fp)
            return super().redirect_request(req, fp, code, msg, headers, newurl)
    opener = urllib.request.build_opener(_SafeRedirect)
    req = urllib.request.Request(url, headers={
        "Accept": "image/avif,image/webp,image/jpeg,image/png,image/*",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    })
    with opener.open(req, timeout=12, context=ssl.create_default_context()) as resp:
        ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if not ctype.startswith("image/") and ctype != "application/octet-stream":
            raise ValueError("封面内容不是图片")
        body = resp.read(2 * 1024 * 1024 + 1)
        if len(body) > 2 * 1024 * 1024 or not body:
            raise ValueError("封面大小异常")
    result = (body, ctype if ctype.startswith("image/") else "image/jpeg")
    with _cover_cache_lock:
        if len(_cover_cache) >= 120:
            _cover_cache.clear()
        _cover_cache[url] = result
    return result


def _olib_search(q: str, limit: int = 12) -> dict:
    q = (q or "").strip()
    if not q:
        return {"ok": False, "error": "请输入书名或作者"}
    uid, ukey = _olib_user()
    if not uid or not ukey:
        return {"ok": False, "error": "没读到 olib 登录态：请先在 olib 里登录一次"}
    ctx = ssl.create_default_context()
    last_err = ""
    for domain in OLIB_DOMAINS:
        url = f"https://{domain}/eapi/book/search"
        body = urllib.parse.urlencode({"message": q, "limit": max(1, min(limit, 30)), "page": 1}).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "*/*",
            "Cookie": f"remix_userid={uid}; remix_userkey={ukey}",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        })
        try:
            resp = urllib.request.urlopen(req, timeout=20, context=ctx)
            data = json.loads(resp.read().decode("utf-8", "ignore"))
            books = data.get("books") if isinstance(data, dict) else None
            if not isinstance(books, list):
                books = []
            out = []
            for b in books:
                if not isinstance(b, dict):
                    continue
                out.append({
                    "id": str(b.get("id") or ""),
                    "hash": str(b.get("hash") or ""),
                    "title": str(b.get("title") or ""),
                    "author": str(b.get("author") or ""),
                    "extension": str(b.get("extension") or ""),
                    "filesize": str(b.get("filesizeString") or b.get("filesize") or ""),
                    "year": str(b.get("year") or ""),
                    "language": str(b.get("language") or ""),
                    "cover": _olib_cover_proxy(b.get("cover"), domain),
                })
            return {"ok": True, "query": q, "domain": domain, "items": out}
        except urllib.error.HTTPError as e:
            last_err = f"{domain} HTTP {e.code}"
        except Exception as e:
            last_err = f"{domain} {type(e).__name__}"
    return {"ok": False, "error": f"搜索失败：{last_err or '无可用镜像'}"}


def _olib_download(book_id: str, book_hash: str, title: str, ext: str) -> dict:
    book_id = str(book_id or "").strip()
    book_hash = str(book_hash or "").strip()
    if not book_id or not book_hash:
        return {"ok": False, "error": "缺少 book_id/hash"}
    uid, ukey = _olib_user()
    if not uid or not ukey:
        return {"ok": False, "error": "没读到 olib 登录态：请先在 olib 里登录一次"}

    key = f"{book_id}:{book_hash}"
    with _book_dl_lock:
        if key in _book_dl_inflight:
            return {"ok": False, "error": "这本书正在下载中，请稍等"}
        _book_dl_inflight.add(key)

    ctx = ssl.create_default_context()
    last_err = ""
    tmp = None
    try:
        for domain in OLIB_DOMAINS:
            try:
                info_url = f"https://{domain}/eapi/book/{urllib.parse.quote(book_id)}/{urllib.parse.quote(book_hash)}/file"
                req = urllib.request.Request(info_url, headers={
                    "Accept": "*/*",
                    "Cookie": f"remix_userid={uid}; remix_userkey={ukey}",
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                })
                resp = urllib.request.urlopen(req, timeout=30, context=ctx)
                data = json.loads(resp.read().decode("utf-8", "ignore"))
                if not isinstance(data, dict) or not data.get("success"):
                    last_err = f"{domain} 返回失败"
                    continue
                fileinfo = data.get("file") or {}
                try:
                    dl = _olib_download_url(fileinfo.get("downloadLink"))
                except ValueError as error:
                    last_err = f"{domain} {error}"
                    continue
                if not dl:
                    last_err = f"{domain} 没拿到下载链接"
                    continue
                ext2 = str(fileinfo.get("extension") or ext or "bin").lstrip(".") or "bin"
                safe = re.sub(r'[\\/:*?"<>|]+', "_", (title or "book").strip())[:120] or "book"
                out_dir = _olib_download_dir()
                out_dir.mkdir(parents=True, exist_ok=True)
                out = out_dir / f"{safe}.{ext2}"
                # Same book (same id/hash key) uses a stable filename (no "(n)" duplicates).
                # If a non-empty file already exists, treat as already downloaded (idempotent).
                # If an empty/broken file exists from a previous failed run, remove it and retry.
                if out.exists():
                    try:
                        existing_size = out.stat().st_size
                    except Exception:
                        existing_size = -1
                    if existing_size > 0:
                        return {"ok": True, "name": out.name,
                                "sizeMB": round(existing_size / 1048576, 2), "skipped": True}
                    try:
                        out.unlink()
                    except Exception:
                        last_err = "无法清理损坏的空文件，已取消重试"
                        continue

                tmp = out.with_name(out.name + f".{os.getpid()}.{int(time.time()*1000)}.part")
                try:
                    if tmp.exists():
                        tmp.unlink()
                except Exception:
                    pass
                dl_req = urllib.request.Request(dl, headers={
                    "Accept": "*/*",
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                    "Referer": f"https://{domain}/",
                })
                expected = 0
                try:
                    expected = int(fileinfo.get("filesize") or 0)
                except Exception:
                    expected = 0
                with urllib.request.urlopen(dl_req, timeout=180, context=ctx) as r2, open(tmp, "wb") as f:
                    try:
                        content_length = int(r2.headers.get("Content-Length") or 0)
                    except (TypeError, ValueError):
                        content_length = 0
                    if content_length > MAX_BOOK_DOWNLOAD_BYTES:
                        raise ValueError("下载文件超过 512 MB 限制。")
                    total = 0
                    while True:
                        chunk = r2.read(1024 * 256)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_BOOK_DOWNLOAD_BYTES:
                            raise ValueError("下载文件超过 512 MB 限制。")
                        f.write(chunk)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except Exception:
                        pass
                size = tmp.stat().st_size if tmp.exists() else 0
                if size <= 0:
                    raise ValueError("下载内容为空（0 字节）")
                if expected > 0 and size < min(expected, 1024):
                    # obviously truncated/tiny compared to expected; guard against empty-body responses
                    raise ValueError(f"下载文件过小（{size} 字节），疑似失败")
                os.replace(str(tmp), str(out))
                tmp = None
                final_size = out.stat().st_size
                if final_size <= 0:
                    # should not happen after replace, but never report a broken success
                    try:
                        out.unlink()
                    except Exception:
                        pass
                    raise ValueError("下载后文件为空（0 字节）")
                return {"ok": True, "name": out.name,
                        "sizeMB": round(final_size / 1048576, 2)}
            except urllib.error.HTTPError as e:
                last_err = f"{domain} HTTP {e.code}"
            except Exception as e:
                last_err = f"{domain} {type(e).__name__}"
            finally:
                if tmp and tmp.exists():
                    try:
                        tmp.unlink()
                    except Exception:
                        pass
                tmp = None
        return {"ok": False, "error": f"下载失败：{last_err or '无可用镜像'}"}
    finally:
        with _book_dl_lock:
            _book_dl_inflight.discard(key)


# ---------- 资讯：保存、试抓、手动与每日抓取 ----------
_news_write_lock = threading.Lock()
_news_fetch_lock = threading.Lock()
_news_preview_lock = threading.Lock()
_features_lock = threading.RLock()
tools_extra.set_lock(_features_lock)


def load_features() -> dict:
    ensure_data()
    return workbench_store.load(FEATURE_FILE)


def save_features(value: dict) -> None:
    with _features_lock:
        workbench_store.save(FEATURE_FILE, value)


def save_topic(payload: dict) -> dict:
    with _features_lock:
        value = load_features()
        tid = (payload.get("id") or "").strip()
        existing = next((i for i, row in enumerate(value["topics"]) if row.get("id") == tid), None)
        raw = {**(value["topics"][existing] if existing is not None else {}), **payload}
        rules = news_feed.normalize(raw)
        name = " ".join(str(raw.get("name") or "").split())[:40]
        if not name:
            raise ValueError("请给订阅主题起个名字。")
        topic = {**rules, "id": tid or secrets.token_hex(5), "name": name,
                 "enabled": bool(raw.get("enabled", True))}
        if existing is None:
            if len(value["topics"]) >= 20:
                raise ValueError("最多创建 20 个订阅主题。")
            value["topics"].append(topic)
        else:
            value["topics"][existing] = topic
        workbench_store.save(FEATURE_FILE, value)
        return topic


def refresh_topic(topic_id: str, *, auto_key: str = "") -> dict:
    if not _news_fetch_lock.acquire(blocking=bool(auto_key)):
        raise BlockingIOError("资讯抓取正在进行，请稍后再试。")
    try:
        value = load_features()
        topic = next((row for row in value["topics"] if row.get("id") == topic_id), None)
        if not topic:
            raise ValueError("订阅主题不存在。")
        rules = news_feed.normalize(topic)
        batches = news_feed.fetch(rules)
        candidates, report, _examples = news_feed.select(batches, [], rules)
        with _news_write_lock:
            existing = news_history()
            by_id = {item.get("id"): item for item in existing}
            by_url = {news_feed.link_key(item.get("url")): item for item in existing if item.get("url")}
            fresh = []
            selected = 0
            for article in candidates:
                old = by_id.get(article.get("id")) or by_url.get(news_feed.link_key(article.get("url")))
                if old:
                    ids = set(old.get("topicIds") or [])
                    ids.add(topic_id)
                    old["topicIds"] = sorted(ids)
                    scores = old.get("topicScores") or {}
                    scores[topic_id] = 3 * len(article.get("hits") or []) + (2 if any(hit.casefold() in article.get("title", "").casefold() for hit in article.get("hits", [])) else 0)
                    old["topicScores"] = scores
                else:
                    article["topicIds"] = [topic_id]
                    article["topicScores"] = {topic_id: 3 * len(article.get("hits") or []) + (2 if any(hit.casefold() in article.get("title", "").casefold() for hit in article.get("hits", [])) else 0)}
                    fresh.append(article)
                selected += 1
            report.update(mode="topic-auto" if auto_key else "topic-manual", topicId=topic_id, count=len(fresh), selected=selected)
            if fresh or selected:
                write_news_json(NEWS_FILE, fresh + existing)
            summary = {"at": report.get("at", datetime.now().strftime("%Y-%m-%d %H:%M")), "count": len(fresh),
                       "selected": selected, "success": report.get("success", 0), "scanned": report.get("scanned", 0),
                       "matched": report.get("matched", 0), "sources": report.get("sources", []), "mode": report["mode"]}
            with _features_lock:
                latest = load_features()
                latest_topic = next((row for row in latest["topics"] if row.get("id") == topic_id), None)
                if latest_topic is not None:
                    latest_topic["lastRun"] = summary
                    if auto_key and report.get("success") == len(report.get("sources", [])) and report.get("success"):
                        latest_topic["lastAuto"] = "topic:" + str(topic_id) + ":" + auto_key
                    workbench_store.save(FEATURE_FILE, latest)
            return {"ok": bool(report.get("success")), "count": len(fresh), "report": summary,
                    "error": "所有来源均读取失败，请查看分源结果。" if not report.get("success") else ""}
    finally:
        _news_fetch_lock.release()


def workbench_summary(data=None) -> dict:
    data = data or collect()
    cal = data.get("cal") or {}
    unfinished = [e for e in (cal.get("todayEvents") or []) if not e.get("done")]
    project_info = data.get("projectSummary") or summarize_projects(data.get("projects") or [])
    lines = [f"工作台每日简报 · {data.get('today', '')}",
             f"今日日程：{len(cal.get('todayEvents') or [])} 项，未完成 {len(unfinished)} 项。",
             f"逾期：{len(cal.get('overdue') or [])} 项，其中高优先级 {sum(1 for e in (cal.get('overdue') or []) if e.get('priority') == 'high')} 项。",
             f"资讯：{data.get('inboxCount', 0)} 条未读；今日 Token：{data.get('todayTokens', 0):,}。",
             f"项目：{project_info.get('active', 0)} 个进行中；未完成任务 {project_info.get('openCount', 0)} 项；7 天内截止 {project_info.get('dueSoonCount', 0)} 个。"]
    lines.extend(f"• {e.get('start') or '待安排'} {e.get('title', '')}" for e in unfinished[:8])
    return {"date": data.get("today", ""), "text": "\n".join(lines), "unfinished": unfinished[:8], "overdue": cal.get("overdue", []),
            "projectSummary": project_info}


def workbench_search(query: str) -> list:
    q = " ".join(str(query or "").split())[:100].casefold()
    if not q:
        return []
    terms = q.split()
    matches = lambda text: all(term in str(text or "").casefold() for term in terms)
    def snippet(value, limit=110):
        text = " ".join(str(value or "").split())
        return text if len(text) <= limit else text[:limit - 1] + "…"
    hits = []
    for item in load_schedule():
        text = " ".join(str(item.get(k) or "") for k in ("title", "note", "projectId"))
        if matches(text):
            hits.append({"type": "schedule", "id": item.get("id"), "title": item.get("title", ""), "date": item.get("date", ""), "note": snippet(item.get("note", ""))})
    for item in load_news():
        text = " ".join(str(item.get(k) or "") for k in ("title", "summary", "source"))
        if matches(text):
            hits.append({"type": "news", "id": item.get("id"), "title": item.get("title", ""), "date": item.get("date", ""), "url": item.get("url", ""), "note": snippet(item.get("summary", ""))})
    features = load_features()
    for project in features.get("projects", []):
        text = json.dumps(project, ensure_ascii=False)
        if matches(text):
            hits.append({"type": "project", "id": project.get("id"), "title": project.get("name", ""), "date": project.get("deadline", ""), "note": snippet(project.get("note", ""))})
    for item in features.get("captures", []):
        text = str(item.get("text") or "")
        if matches(text):
            hits.append({"type": "capture", "id": item.get("id"), "title": snippet(text, 140), "date": item.get("created", "")[:10], "note": ""})
    return hits[:40]


def _safe_web_url(value):
    value = str(value or "").strip()[:2048]
    if not news_feed.web_url(value):
        raise ValueError("网址只能使用 http:// 或 https:// 地址。")
    return value


def _feature_mutate(callback):
    with _features_lock:
        value = load_features()
        result = callback(value)
        workbench_store.save(FEATURE_FILE, value)
        return result


def save_project(payload):
    name = " ".join(str(payload.get("name") or "").split())[:80]
    if not name:
        raise ValueError("项目名称不能为空。")
    links = []
    for row in payload.get("links", [])[:20] if isinstance(payload.get("links"), list) else []:
        if isinstance(row, dict) and row.get("url"):
            links.append({"label": " ".join(str(row.get("label") or row["url"]).split())[:80], "url": _safe_web_url(row["url"])})
    project = {"id": str(payload.get("id") or secrets.token_hex(5))[:40], "name": name,
               "note": str(payload.get("note") or "").strip()[:4000],
               "folder": str(payload.get("folder") or "").strip()[:500],
               "deadline": str(payload.get("deadline") or "")[:10], "links": links,
               "newsIds": list(dict.fromkeys(str(x)[:80] for x in (payload.get("newsIds") or []) if isinstance(x, str)))[:100]}
    def apply(value):
        idx = next((i for i, row in enumerate(value["projects"]) if row.get("id") == project["id"]), None)
        if idx is None:
            if len(value["projects"]) >= 200:
                raise ValueError("最多创建 200 个项目。")
            value["projects"].append(project)
        else:
            value["projects"][idx] = {**value["projects"][idx], **project}
        return project
    return _feature_mutate(apply)


def _project_news_ids(project):
    values = project.get("newsIds")
    if not isinstance(values, list):
        values = project.get("news_ids") if isinstance(project.get("news_ids"), list) else []
    return list(dict.fromkeys(str(value).strip()[:80] for value in values if str(value).strip()))[:100]


def _schedule_project_id(item):
    value = item.get("projectId")
    if value in (None, ""):
        value = item.get("project_id")
    return str(value or "").strip()


def _project_task_view(item, today):
    row = dict(item)
    row["projectId"] = _schedule_project_id(item)
    if item.get("repeat"):
        row["done"] = bool(schedule_tools.done_on(item, today))
        if schedule_tools.occurrence(item, today):
            row["occurrenceDate"] = today
    else:
        row["done"] = bool(item.get("done"))
    return row


def project_rows(features=None, articles=None, today=None):
    features = load_features() if features is None else features
    tasks = load_schedule()
    articles = load_news() if articles is None else articles
    today = str(today or date.today().isoformat())[:10]
    news_by_id = {str(item.get("id")): item for item in articles if isinstance(item, dict) and item.get("id") is not None}
    out = []
    for raw in features.get("projects", []):
        project = dict(raw)
        project_id = str(project.get("id") or "").strip()
        linked = [item for item in tasks if _schedule_project_id(item) == project_id]
        task_views = [_project_task_view(item, today) for item in linked]
        task_views.sort(key=lambda item: (bool(item.get("done")), item.get("date") or "9999-99-99", item.get("start") or "99:99", item.get("title") or ""))
        project["id"] = project_id
        project["taskCount"] = len(task_views)
        project["doneCount"] = sum(1 for item in task_views if item.get("done"))
        project["openCount"] = project["taskCount"] - project["doneCount"]
        project["progress"] = round(100 * project["doneCount"] / len(task_views)) if task_views else 0
        project["progressDate"] = today
        project["tasks"] = task_views[:50]
        news_ids = _project_news_ids(project)
        linked_news = [news_by_id[item_id] for item_id in news_ids if item_id in news_by_id]
        project["newsIds"] = news_ids
        project["newsCount"] = len(linked_news)
        project["missingNewsCount"] = max(0, len(news_ids) - len(linked_news))
        project["linkedNews"] = [{"id": item.get("id"), "title": item.get("title", ""),
                                  "source": item.get("source", ""), "date": item.get("date", ""),
                                  "published": item.get("published", ""), "url": item.get("url", "")}
                                 for item in linked_news]
        out.append(project)
    return out


def summarize_projects(projects, today=None):
    today = date.fromisoformat(str(today or date.today().isoformat())[:10])
    due_limit = today + timedelta(days=7)
    due_soon = 0
    overdue = 0
    total_tasks = 0
    done_tasks = 0
    rows = []
    for project in projects or []:
        total = int(project.get("taskCount") or 0)
        done = min(total, max(0, int(project.get("doneCount") or 0)))
        open_count = max(0, total - done)
        total_tasks += total
        done_tasks += done
        deadline = str(project.get("deadline") or "")[:10]
        deadline_date = workbench_store_date_value(deadline)
        if deadline_date and deadline_date < today:
            overdue += 1
            status = "overdue"
        elif deadline_date and deadline_date <= due_limit:
            due_soon += 1
            status = "due"
        elif total and done >= total:
            status = "done"
        else:
            status = "active"
        open_task = next((item.get("title", "") for item in project.get("tasks", []) if not item.get("done")), "")
        rows.append({"id": project.get("id", ""), "name": project.get("name", ""), "deadline": deadline,
                     "taskCount": total, "doneCount": done, "openCount": open_count,
                     "progress": int(project.get("progress") or 0), "newsCount": int(project.get("newsCount") or 0),
                     "status": status, "nextTask": open_task, "note": str(project.get("note") or "")[:160]})
    rows.sort(key=lambda item: (0 if item["status"] == "overdue" else 1 if item["status"] == "due" else 2 if item["status"] == "active" else 3,
                                item.get("deadline") or "9999-99-99", item.get("name") or ""))
    completed = sum(1 for item in rows if item["status"] == "done")
    return {"total": len(rows), "active": len(rows) - completed, "completed": completed,
            "taskCount": total_tasks, "doneCount": done_tasks, "openCount": total_tasks - done_tasks,
            "dueSoonCount": due_soon, "overdueCount": overdue, "rows": rows[:100],
            "text": ("项目：还没有本地项目。" if not rows else
                     f"项目：{len(rows) - completed} 个进行中；未完成任务 {total_tasks - done_tasks} 项；"
                     f"7 天内截止 {due_soon} 个；关联资讯 {sum(item['newsCount'] for item in rows)} 条。")}


def workbench_store_date_value(value):
    try:
        return date.fromisoformat(str(value or ""))
    except (TypeError, ValueError):
        return None


def daily_shortlist(articles, today, features):
    by_id = {topic.get("id"): topic.get("name", "") for topic in features.get("topics", [])}
    rows = []
    for item in articles:
        if item.get("date") != today:
            continue
        scores = item.get("topicScores") or {}
        score = sum(int(value or 0) for value in scores.values())
        if not score:
            score = 2 * len(item.get("hits") or [])
        rows.append({**item, "score": score,
                     "topics": [by_id[key] for key in (item.get("topicIds") or []) if key in by_id]})
    return sorted(rows, key=lambda item: (item["score"], item.get("published") or ""), reverse=True)[:5]


def load_settings() -> dict:
    stored = load_json(SETTINGS_FILE, {})
    return {**news_feed.DEFAULTS, **stored} if isinstance(stored, dict) else dict(news_feed.DEFAULTS)


def load_news() -> list:
    items = load_json(NEWS_FILE, [])
    return [n for n in items if isinstance(n, dict)] if isinstance(items, list) else []


def news_report() -> dict:
    report = load_json(NEWS_REPORT_FILE, {})
    return report if isinstance(report, dict) else {}


def write_news_json(path, data):
    # 轮询和定时任务可能同时读取；同目录写完再替换，避免读到半份 JSON。
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, encoding='utf-8', delete=False) as f:
            tmp = Path(f.name)
            json.dump(data, f, ensure_ascii=False, indent=2)
        tmp.replace(path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def news_history() -> list:
    # 意外损坏的历史不能被当作空列表覆盖。
    items = load_json(NEWS_FILE, None)
    if not isinstance(items, list) or not all(isinstance(n, dict) for n in items):
        raise ValueError('读取资讯历史失败，请检查 数据/news.json。')
    return items


def news_rules(changes, *, save=False):
    with _news_write_lock:
        current = load_json(SETTINGS_FILE, None) if SETTINGS_FILE.exists() else {}
        if not isinstance(current, dict):
            raise ValueError('无法读取 settings.json，请检查配置文件。')
        rules = news_feed.normalize({**current, **changes})
        if save:
            write_news_json(SETTINGS_FILE, {**current, **rules})
    return rules


def refresh_news(draft=None, *, auto_key=''):
    # 网络请求期间不占用写锁；返回后再读取最新已读状态。试抓不会阻塞自动抓取。
    preview = draft is not None
    lock = _news_preview_lock if preview else _news_fetch_lock
    if not lock.acquire(blocking=bool(auto_key)):
        raise BlockingIOError('同类抓取正在进行，请稍后再试。')
    try:
        rules = news_rules(draft or {})
        batches = news_feed.fetch(rules)
        with _news_write_lock:
            existing = news_history()
            fresh, report, examples = news_feed.select(batches, existing, rules)
            report['mode'] = 'preview' if preview else ('auto' if auto_key else 'manual')
            result = {'ok': bool(report['success']), 'report': report, 'count': len(fresh)}
            if not result['ok']:
                result['error'] = '所有来源均读取失败，请查看分源结果。'
            if preview:
                result['items'] = examples
                return result
            if fresh:
                write_news_json(NEWS_FILE, fresh + existing)
            previous_auto = news_report().get('lastAuto', '')
            complete = report.get('success') == len(report.get('sources', [])) and bool(report.get('success'))
            report['lastAuto'] = auto_key if auto_key and complete else previous_auto
            write_news_json(NEWS_REPORT_FILE, report)
            result['total'] = len(existing) + len(fresh)
            return result
    finally:
        lock.release()


def mark_news(nid, status):
    if not nid or status not in ('inbox', 'done'):
        raise ValueError('请选择文章和有效的阅读状态。')
    with _news_write_lock:
        items = news_history()
        for item in items:
            if item.get('id') == nid:
                if item.get('status') != status:
                    item['status'] = status
                    write_news_json(NEWS_FILE, items)
                return {'ok': True, 'status': status}
    raise ValueError('文章不存在，请刷新后重试。')


_auto_attempts = {}


def _due_key(now, enabled, scheduled_time):
    current = now.strftime('%H:%M')
    if not enabled or current < scheduled_time:
        return ''
    return now.strftime('%Y-%m-%d ') + scheduled_time


def _auto_ready(key, completed):
    if not key or completed == key:
        return False
    return time.monotonic() - _auto_attempts.get(key, 0.0) >= 300


def scheduled_news(now):
    settings = load_settings()
    key = _due_key(now, settings.get('newsAutoEnabled'), settings.get('newsAutoTime', '08:30'))
    if _auto_ready(key, news_report().get('lastAuto', '')):
        _auto_attempts[key] = time.monotonic()
        try:
            refresh_news(auto_key=key)
        except Exception as error:
            print('资讯定时抓取失败：', error, file=sys.stderr)
    features = load_features()
    for topic in features.get('topics', []):
        topic_key = _due_key(now, topic.get('newsAutoEnabled'), topic.get('newsAutoTime', '08:30'))
        slot = 'topic:' + str(topic.get('id')) + ':' + topic_key if topic_key else ''
        if not topic.get('enabled', True) or not _auto_ready(slot, topic.get('lastAuto', '')):
            continue
        _auto_attempts[slot] = time.monotonic()
        try:
            refresh_topic(topic.get('id', ''), auto_key=topic_key)
        except Exception as error:
            print('主题资讯定时抓取失败：', error, file=sys.stderr)


def scheduled_backup(now):
    features = load_features()
    settings = features.setdefault('settings', {})
    key = now.strftime('%Y-%m-%d')
    if now.strftime('%H:%M') < '03:15' or settings.get('lastBackup') == key:
        return
    settings['lastBackup'] = key
    save_features(features)
    try:
        workbench_store.backup(ROOT, DATA_DIR, BACKUP_DIR, SETTINGS_FILE)
    except Exception:
        settings.pop('lastBackup', None)
        save_features(features)
        raise


def scheduler_loop() -> None:
    while True:
        try:
            now = datetime.now()
            scheduled_news(now)
            scheduled_backup(now)
        except Exception as error:
            print('资讯定时抓取失败：', error, file=sys.stderr)
        time.sleep(30)


# ---------- 数据组装 ----------

def collect() -> dict:
    today = date.today().isoformat()
    tokens_map = load_tokens()
    ledger_rows = load_ledger()
    # 自动来源只在内存中聚合；它们永远不写入 ledger.json。
    cc = cc_usage_by_day()
    cc_today = cc.get(today, {"tin": 0, "tout": 0, "cacheR": 0, "cacheW": 0, "cost": 0.0, "n": 0, "fresh": 0, "total": 0})
    oc = oc_usage(93)
    features = load_features()
    oc_days = {row["date"]: row for row in oc.get("daily", [])}
    oc_today = oc_days.get(today, {})

    def auto_row(day_key, source_id, source_name, source_data, usage, model=""):
        usage = usage or {}
        return {
            "date": day_key, "sourceId": source_id, "source": source_name,
            "sourceMode": "auto", "provider": str(usage.get("provider") or ""),
            "model": str(usage.get("model") or model or "自动日汇总"),
            "tin": int(usage.get("tin") or 0), "tout": int(usage.get("tout") or 0),
            "cacheR": int(usage.get("cacheR") or 0), "cacheW": int(usage.get("cacheW") or 0),
            "fresh": int(usage.get("fresh") or 0), "cost": usage.get("cost", 0),
            "turns": int(usage.get("turns", usage.get("n", 0)) or 0),
        }

    auto_by_day = {}
    for day_key, day_row in cc.items():
        model_rows = day_row.get("byModel") or {}
        if model_rows:
            for model_key, usage in model_rows.items():
                auto_by_day.setdefault(day_key, []).append(auto_row(
                    day_key, "command_code", "Command Code", day_row, usage,
                    model=usage.get("model") or model_key.split("\x1f", 1)[-1]))
        else:
            auto_by_day.setdefault(day_key, []).append(auto_row(day_key, "command_code", "Command Code", day_row, day_row))
    for day_key, day_row in oc_days.items():
        model_rows = day_row.get("byModel") or {}
        if model_rows:
            for model_key, usage in model_rows.items():
                auto_by_day.setdefault(day_key, []).append(auto_row(
                    day_key, "opencode", "OpenCode", day_row, usage,
                    model=usage.get("model") or model_key.split("\x1f", 1)[-1]))
        else:
            auto_by_day.setdefault(day_key, []).append(auto_row(day_key, "opencode", "OpenCode", day_row, day_row))

    ledger_by_day = {}
    for row in ledger_rows:
        ledger_by_day.setdefault(str(row.get("date") or ""), []).append(row)
    min_day = (date.today() - __import__("datetime").timedelta(days=92)).isoformat()
    ledger_dates = {str(row.get("date") or "") for row in ledger_rows if schedule_tools.date_value(row.get("date"))}
    legacy_dates = {str(key) for key in tokens_map if schedule_tools.date_value(key)}
    date_keys = set(cc.keys()) | set(oc_days) | legacy_dates | ledger_dates
    all_dates = sorted((key for key in date_keys if min_day <= key <= today), reverse=True)[:93]

    def manual_row(row, *, legacy=False):
        source_id = row.get("sourceId") or _token_source_id(row.get("platform"))
        source_name = str(row.get("sourceName") or row.get("platform") or "其他")
        if source_id in TOKEN_AUTO_SOURCE_IDS:
            source_name += "（旧手填）"
        return {
            "date": str(row.get("date") or ""), "sourceId": source_id,
            "source": source_name, "sourceMode": "manual" if not legacy else "manual-legacy",
            "provider": str(row.get("provider") or ""), "model": str(row.get("model") or "手动记录"),
            "tin": int(row.get("tokenIn") or 0), "tout": int(row.get("tokenOut") or 0),
            "cacheR": int(row.get("cacheR") or 0), "cacheW": int(row.get("cacheW") or 0),
            "fresh": int(row.get("fresh") if row.get("fresh") is not None else row.get("tokensTotal") or 0),
            "cost": row.get("cost", 0), "turns": 1,
        }

    def legacy_row(day_key, row):
        return {
            "date": day_key, "sourceId": "other", "source": "手动日汇总",
            "sourceMode": "manual-legacy", "provider": "", "model": "手动日汇总",
            "tin": int(row.get("tokenIn") or 0), "tout": int(row.get("tokenOut") or 0),
            "cacheR": 0, "cacheW": 0, "fresh": int(row.get("tokensTotal") or 0),
            "cost": row.get("cost", 0), "turns": 1,
        }

    # 同一天允许 Claude/Codex 等手动来源和自动来源并存；所有旧手填的
    # Command Code/OpenCode 行都被跳过，防止 reader 冷启动或恢复后双计。
    token_model_days = []
    daily_rows = {}
    for day_key in all_dates:
        rows = list(auto_by_day.get(day_key, []))
        auto_source_ids = {row["sourceId"] for row in rows}
        for row in ledger_by_day.get(day_key, []):
            source_id = row.get("sourceId") or _token_source_id(row.get("platform"))
            if source_id in TOKEN_AUTO_SOURCE_IDS:
                continue
            rows.append(manual_row(row))
        if not rows and day_key in tokens_map:
            rows.append(legacy_row(day_key, tokens_map[day_key]))
        daily_rows[day_key] = rows
        token_model_days.extend(rows)

    def sum_rows(rows, day_key):
        labels = []
        out = {"date": day_key, "tokensTotal": 0, "tokenIn": 0, "tokenOut": 0,
               "cost": 0.0, "cacheR": 0, "cacheW": 0, "total": 0, "n": 0}
        for row in rows:
            label = row.get("source") or row.get("sourceId") or "其他"
            if label not in labels:
                labels.append(label)
            tin, tout = int(row.get("tin") or 0), int(row.get("tout") or 0)
            out["tokensTotal"] += int(row.get("fresh") or 0)
            out["tokenIn"] += tin; out["tokenOut"] += tout
            out["cacheR"] += int(row.get("cacheR") or 0); out["cacheW"] += int(row.get("cacheW") or 0)
            out["total"] += tin + tout; out["n"] += int(row.get("turns") or 0)
            try:
                out["cost"] += float(row.get("cost") or 0)
            except (TypeError, ValueError):
                pass
        out["cost"] = round(out["cost"], 8)
        out["source"] = "+".join(labels)
        return out

    tokens = []
    for d in reversed(all_dates):
        tokens.append(sum_rows(daily_rows.get(d, []), d))
    month_sum = sum(row["tokensTotal"] for row in tokens if row["date"].startswith(today[:7]))
    settings = load_settings()
    all_news = load_news()
    news = all_news[:settings['newsLimit']]
    news_by_date = {}
    for n in all_news:
        dk = (n.get("date") or "")[:10]
        if dk:
            news_by_date[dk] = news_by_date.get(dk, 0) + 1
    # 书架：olib 下载目录（books/）+ 系统 Downloads 兜底，按修改时间倒序
    shelf, seen_names = [], set()
    cover_map = _olib_cover_map()
    for base in [_olib_download_dir(), DOWNLOAD_DIR]:
        if not base.exists():
            continue
        for p in base.iterdir():
            if p.is_file() and p.suffix.lower() in (".epub", ".pdf", ".mobi", ".azw3", ".fb2") and p.name not in seen_names:
                seen_names.add(p.name)
                stem = p.stem
                shelf.append({"name": p.name, "stem": stem, "ext": p.suffix.lower().lstrip("."),
                              "sizeMB": round(p.stat().st_size / 1048576, 1),
                              "cover": cover_map.get(" ".join(stem.split()).casefold(), ""),
                              "time": date.fromtimestamp(p.stat().st_mtime).isoformat()})
    shelf.sort(key=lambda x: x["time"], reverse=True)
    recent = shelf[:5]
    projects = project_rows(features, all_news, today)
    project_summary = summarize_projects(projects, today)
    month_days = sum(1 for row in tokens if row["date"].startswith(today[:7]) and row["tokensTotal"])
    rates = features.get("settings", {}).get("modelRates", {})
    token_models = {}
    for row in token_model_days:
        if not row.get("date", "").startswith(today[:7]) or row.get("date", "") > today:
            continue
        row_key = (row.get("sourceId", "other"), row.get("provider", ""), row.get("model", ""))
        dest = token_models.setdefault(row_key, {
            "model": row.get("model", ""), "provider": row.get("provider", ""),
            "source": row.get("source", "其他"), "sourceId": row.get("sourceId", "other"),
            "sourceMode": row.get("sourceMode", "manual"),
            "tin": 0, "tout": 0, "cacheR": 0, "cacheW": 0, "fresh": 0,
            "cost": 0.0, "turns": 0,
        })
        for key in ("tin", "tout", "cacheR", "cacheW", "fresh", "cost"):
            try:
                dest[key] += row.get(key, 0) or 0
            except (TypeError, ValueError):
                pass
        dest["turns"] += int(row.get("turns", 0) or 0)
    def priced_cost(row):
        model, provider = str(row.get("model") or ""), str(row.get("provider") or "")
        rate = (rates.get(provider + "\x1f" + model) or rates.get(model)) if isinstance(rates, dict) else None
        if not isinstance(rate, dict) or not all(key in rate for key in ("input", "output", "cacheRead", "cacheWrite")):
            try: return max(0.0, float(row.get("cost") or 0))
            except (TypeError, ValueError): return 0.0
        def rate_value(name):
            try:
                value = float(rate.get(name, 0) or 0)
                return value if math.isfinite(value) and value >= 0 else 0.0
            except (TypeError, ValueError): return 0.0
        fresh_input = max(0, int(row.get("tin") or 0) - int(row.get("cacheR") or 0))
        return (fresh_input * rate_value("input") + int(row.get("tout") or 0) * rate_value("output")
                + int(row.get("cacheR") or 0) * rate_value("cacheRead")
                + int(row.get("cacheW") or 0) * rate_value("cacheWrite")) / 1_000_000
    estimated_cost = sum(priced_cost(row) for row in token_model_days if str(row.get("date", "")).startswith(today[:7]))
    today_token_row = next((row for row in tokens if row.get("date") == today), {})

    token_source_rows = token_source_catalog(cc, oc)
    return {
        "today": today,
        "tokens": tokens,
        "todayTokens": int(today_token_row.get("tokensTotal") or 0),
        "todayTokenIn": int(today_token_row.get("tokenIn") or 0),
        "todayTokenOut": int(today_token_row.get("tokenOut") or 0),
        "todayCacheR": int(today_token_row.get("cacheR") or 0),
        "todayCacheW": int(today_token_row.get("cacheW") or 0),
        "todayTotalTokens": int(today_token_row.get("total") or 0),
        "todayCost": today_token_row.get("cost", 0),
        "todayTurns": int(today_token_row.get("n") or 0),
        "monthTokens": month_sum,
        "ccAvailable": bool(cc),
        "ccByModel": cc_today.get("byModel", {}),
        "ocAvailable": oc.get("available", False),
        "ocByModel": oc.get("byModel", {}),
        "ocTodayFresh": oc.get("todayFresh", 0),
        "ocMonthFresh": oc.get("monthFresh", 0),
        "ocMonthCost": oc.get("monthCost", 0),
        "ocSessions": oc.get("sessions", 0),
        "ocDays": oc.get("daily", []),
        "tokenDays": tokens,
        "tokenMonthDays": month_days,
        "tokenEstimatedCost": round(estimated_cost, 4),
        "tokenModelRows": sorted(token_models.values(), key=lambda row: (row["source"], row["provider"], row["model"])),
        "tokenByModelDays": token_model_days,
        "tokenSettings": features.get("settings", {}),
        "tokenSources": token_source_rows,
        "tokenAdapterGuide": TOKEN_ADAPTER_GUIDE,
        "tokenRecords": ledger_rows,
        "projects": projects,
        "projectSummary": project_summary,
        "features": features,
        "dailyShortlist": daily_shortlist(all_news, today, features),
        "ledger": ledger_rows,
        "cal": schedule_view(),
        "news": news,
        "allNews": all_news,
        "newsByDate": news_by_date,
        "inboxCount": sum(1 for n in all_news if n.get("status") == "inbox"),
        "recentDownloads": recent,
        "shelf": shelf,
        "olibAvailable": bool(_olib_user()[0]),
        "olibQuota": _olib_quota(),
        "olibDownloadDir": "本机书架目录（跟随 olib 设置；未设置时使用工作台 books/）",
        "newsSettings": {k: settings[k] for k in news_feed.DEFAULTS},
        "newsCatalog": news_feed.CATALOG,
        "newsReport": news_report(),
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def end_headers(self):
        # 全站统一的保守安全响应头：防 MIME 嗅探、点击劫持、引用泄露、外部未授权资源加载。
        # 页面仍含内联脚本/样式与 https 封面图，故 CSP 保留 'unsafe-inline' 与 https 图片源；
        # connect-src 仅允许同源，前端不直连任何外部接口（olib/RSS 都走后端 /api）。
        try:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                "default-src 'self'; "
                "img-src 'self' data: https:; "
                "style-src 'self' 'unsafe-inline'; "
                "script-src 'self' 'unsafe-inline'; "
                "font-src 'self' data:; "
                "connect-src 'self'; "
                "frame-ancestors 'none'; "
                "base-uri 'self'; "
                "form-action 'self'")
        except Exception:
            pass
        super().end_headers()

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body_json(self) -> dict:
        try:
            length = max(0, int(self.headers.get("Content-Length") or 0))
        except (TypeError, ValueError):
            return {}
        if length > 2_000_000:
            return {}
        raw = self.rfile.read(length) if length else b"{}"
        ctype = (self.headers.get("Content-Type") or "").lower()
        try:
            if "application/x-www-form-urlencoded" in ctype:
                q = parse_qs(raw.decode("utf-8", errors="replace"), keep_blank_values=True)
                return {k: (v[0] if v else "") for k, v in q.items()}
            value = json.loads(raw.decode("utf-8"))
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}

    # ---------- 会话 ----------
    def _cookies(self) -> dict:
        out = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip()] = v.strip()
        return out

    def _authed(self) -> bool:
        if not auth_enabled():
            return True
        return self._cookies().get(SESSION_COOKIE) in SESSIONS

    def _require(self) -> bool:
        if self._authed():
            return True
        self._json({"ok": False, "error": "需要登录", "needLogin": True}, code=401)
        return False

    def _set_session(self) -> str:
        token = secrets.token_urlsafe(24)
        SESSIONS.add(token)
        return token

    def _redirect(self, location: str):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_GET(self):
        if self.path.startswith("/api/auth/status"):
            self._json({"enabled": auth_enabled(), "authed": self._authed()})
            return
        if self.path.startswith("/api/auth/logout"):
            tok = self._cookies().get(SESSION_COOKIE)
            SESSIONS.discard(tok)
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", f"{SESSION_COOKIE}=; Path=/; Max-Age=0; SameSite=Lax")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        if self.path.startswith("/api/") and not self._require():
            return
        _extra = tools_extra.handle_get(self.path, urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)) if self.path.split("?", 1)[0] == "/api/tools/snippets" else None
        if _extra is not None:
            _code, _payload = _extra
            self._json(_payload, code=_code)
            return
        if self.path.startswith("/api/data"):
            ensure_data(); self._json(collect()); return
        if self.path.split("?", 1)[0] == "/api/token/sources":
            # Keep this lightweight: OpenCode returns its current cache immediately
            # and refreshes in the background when stale.  Command Code is a local
            # read, so the catalog reflects the same availability as /api/data.
            cc = cc_usage_by_day()
            oc = oc_usage(93)
            self._json({"ok": True, "sources": token_source_catalog(cc, oc), "adapterGuide": TOKEN_ADAPTER_GUIDE})
            return
        if self.path.split("?", 1)[0] == "/api/schedule/export-ics":
            body = schedule_tools.export_ics(load_schedule()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/calendar; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="workbench.ics"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/api/workbench/search"):
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("q", [""])[0]
            self._json({"ok": True, "results": workbench_search(query)})
            return
        if self.path.startswith("/api/workbench/summary"):
            self._json({"ok": True, **workbench_summary()})
            return
        if self.path.startswith("/api/backup/list"):
            self._json({"ok": True, "backups": workbench_store.backups(BACKUP_DIR)})
            return
        if self.path.startswith("/api/vault/status"):
            token = self.headers.get("X-Vault-Token", "")
            self._json(vault_status(token))
            return
        if self.path.startswith("/api/vault/list"):
            token = self.headers.get("X-Vault-Token", "")
            obj, code = vault_list(token)
            self._json(obj, code=code)
            return
        if self.path.startswith("/api/book/cover"):
            url = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("url", [""])[0]
            safe_url = _olib_cover_url(url)
            if not safe_url:
                self.send_error(400, "cover url rejected")
                return
            try:
                body, ctype = _fetch_olib_cover(safe_url)
            except Exception:
                self.send_error(502, "cover unavailable")
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/vendor/"):
            name = Path(self.path.split("?", 1)[0]).name
            p = ROOT / "vendor" / name
            if p.exists() and p.is_file():
                body = p.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript; charset=utf-8")
                self.send_header("Cache-Control", "max-age=86400")
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404); self.end_headers()
            return
        if self.path.split("?", 1)[0] in ("/", "/index.html"):
            p = ROOT / "index.html"
            if p.exists():
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(p.read_bytes())
            else:
                self.send_response(404); self.end_headers()
            return
        if self.path.split("?", 1)[0] in ("/workbench.js", "/workbench.css", "/tools_extra.js", "/tools_extra.css"):
            name = self.path.split("?", 1)[0].lstrip("/")
            p = ROOT / name
            if p.is_file():
                body = p.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/javascript; charset=utf-8" if name.endswith(".js") else "text/css; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404); self.end_headers()
            return
        self.send_response(404); self.end_headers()

    def do_POST(self):
        try:
            body_length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            self.close_connection = True
            self._json({"ok": False, "error": "请求长度无效。"}, code=400)
            return
        if body_length > 2_000_000:
            self.close_connection = True
            self._json({"ok": False, "error": "请求内容超过 2 MB。"}, code=413)
            return
        if self.path.startswith("/api/auth/login"):
            data = self._body_json()
            pw = (data.get("password") or "")
            is_form = "application/x-www-form-urlencoded" in (self.headers.get("Content-Type") or "").lower()
            if check_password(pw):
                token = self._set_session()
                if is_form:
                    self.send_response(303)
                    self.send_header("Location", "/?login=ok")
                    self.send_header("Set-Cookie", f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000")
                    self.end_headers()
                else:
                    token = self._set_session()
                    body = json.dumps({"ok": True}, ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Set-Cookie", f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                return
            if is_form:
                self.send_response(303)
                self.send_header("Location", "/?login=failed")
                self.end_headers()
            else:
                self._json({"ok": False, "error": "密码不对"}, code=401)
            return
        if self.path.startswith("/api/auth/set"):
            data = self._body_json()
            pw = (data.get("password") or "").strip()
            if len(pw) < 4:
                self._json({"ok": False, "error": "密码至少 4 位"}, code=400); return
            if auth_enabled() and not self._authed():
                self._json({"ok": False, "error": "需要先登录当前密码"}, code=401); return
            set_password(pw)
            token = self._set_session()
            body = json.dumps({"ok": True, "enabled": True}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Set-Cookie", f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/api/auth/off"):
            data = self._body_json()
            if auth_enabled():
                if not self._authed():
                    self._json({"ok": False, "error": "需要先登录"}, code=401); return
                if not check_password((data.get("password") or "")):
                    self._json({"ok": False, "error": "当前密码不对"}, code=401); return
                try:
                    AUTH_FILE.unlink()
                except Exception:
                    pass
                SESSIONS.clear()
            self._json({"ok": True, "enabled": False})
            return
        if self.path.startswith("/api/") and not self._require():
            return
        _extra = tools_extra.handle_post(self.path, self._body_json()) if self.path.split("?", 1)[0] == "/api/tools/snippets" else None
        if _extra is not None:
            _code, _payload = _extra
            self._json(_payload, code=_code)
            return
        if self.path.startswith("/api/vault/setup"):
            data = self._body_json()
            obj, code = vault_setup(data.get("password") or "")
            self._json(obj, code=code)
            return
        if self.path.startswith("/api/vault/unlock"):
            data = self._body_json()
            obj, code = vault_unlock(data.get("password") or "")
            self._json(obj, code=code)
            return
        if self.path.startswith("/api/vault/lock"):
            token = self.headers.get("X-Vault-Token", "")
            obj, code = vault_lock(token)
            self._json(obj, code=code)
            return
        if self.path.startswith("/api/vault/entry/save"):
            data = self._body_json()
            token = self.headers.get("X-Vault-Token", "")
            entry = data.get("entry") if isinstance(data.get("entry"), dict) else data
            obj, code = vault_entry_save(token, entry)
            self._json(obj, code=code)
            return
        if self.path.startswith("/api/vault/entry/delete"):
            data = self._body_json()
            token = self.headers.get("X-Vault-Token", "")
            obj, code = vault_entry_delete(token, data.get("id") or "")
            self._json(obj, code=code)
            return
        if self.path.startswith("/api/schedule/save") or self.path.startswith("/api/schedule/add") or self.path.startswith("/api/schedule/update"):
            data = self._body_json()
            title = (data.get("title") or "").strip()
            is_backlog = bool(data.get("backlog"))
            raw_date = (data.get("date") or "").strip()
            if is_backlog:
                dstr = ""
            else:
                dstr = raw_date  # 允许空日期=待办池；新建时前端会默认带上选中日期
            if not title:
                self._json({"ok": False, "error": "标题不能为空"}, code=400); return
            for field, label in (("date", "日期"), ("end_date", "结束日期"), ("deadline", "截止日期"), ("repeatUntil", "重复截止日期")):
                value = str(data.get(field) or "").strip()
                if value and not schedule_tools.date_value(value):
                    self._json({"ok": False, "error": label + "格式无效。"}, code=400); return
            for field, label in (("start", "开始时间"), ("end", "结束时间")):
                value = str(data.get(field) or "").strip()
                if value and schedule_tools.time_minutes(value) is None:
                    self._json({"ok": False, "error": label + "格式无效。"}, code=400); return
            try:
                estimate = int(data.get("estimate") or 0)
            except (TypeError, ValueError):
                self._json({"ok": False, "error": "预计分钟必须是整数。"}, code=400); return
            if estimate < 0 or estimate > 1440:
                self._json({"ok": False, "error": "预计分钟范围应为 0–1440。"}, code=400); return
            if data.get("start") and data.get("end") and data["end"] <= data["start"]:
                self._json({"ok": False, "error": "结束时间必须晚于开始时间；跨午夜请拆成两条日程。"}, code=400); return
            if not dstr and not is_backlog:
                # 允许作为待办池事项（无日期）
                pass
            kind_check = data.get("kind") if data.get("kind") in ("point", "event", "anniversary") else "point"
            if kind_check == "anniversary" and not dstr:
                self._json({"ok": False, "error": "纪念日需要填写日期"}, code=400); return
            items = load_schedule()
            import uuid
            endd = (data.get("end_date") or "").strip()
            if endd and endd < dstr:
                self._json({"ok": False, "error": "结束日期不能早于开始日期。"}, code=400); return
            kind = data.get("kind") if data.get("kind") in ("point", "event", "anniversary") else "point"
            repeat = data.get("repeat") if data.get("repeat") in ("daily", "weekdays", "weekly", "monthly", "yearly") else ""
            repeat_days = data.get("repeatDays") or []
            if not isinstance(repeat_days, list) or len(repeat_days) > 7 or any(not isinstance(day, int) or isinstance(day, bool) or day < 0 or day > 6 for day in repeat_days):
                self._json({"ok": False, "error": "重复星期设置无效。"}, code=400); return
            if kind == "anniversary":
                repeat = "yearly"
            ev = {
                "id": (data.get("id") or "").strip() or uuid.uuid4().hex[:8],
                "title": title[:60],
                "date": dstr,
                "end_date": "" if kind == "anniversary" else endd,
                "start": "" if kind == "anniversary" else (data.get("start") or "").strip(),
                "end": "" if kind == "anniversary" else (data.get("end") or "").strip(),
                "kind": kind,
                "priority": data.get("priority") if data.get("priority") in ("high", "mid", "low") else "mid",
                "estimate": estimate,
                "repeat": repeat,
                "repeatDays": sorted(set(repeat_days)),
                "repeatUntil": (data.get("repeatUntil") or "").strip(),
                "deadline": (data.get("deadline") or "").strip(),
                "projectId": (data.get("projectId") or "").strip()[:40],
                "note": (data.get("note") or "").strip()[:200],
                "done": bool(data.get("done", False)),
            }
            # update if id exists
            found = False
            for i, it in enumerate(items):
                if it.get("id") == ev["id"] and data.get("id"):
                    ev["done"] = bool(it.get("done"))
                    ev["doneDates"] = it.get("doneDates") or it.get("done_dates") or []
                    if "done" in data:
                        ev["done"] = bool(data.get("done"))
                    # The schedule editor predates project links and omits
                    # projectId. Preserve an existing link unless the API
                    # caller explicitly sends projectId to change it.
                    if "projectId" not in data:
                        ev["projectId"] = _schedule_project_id(it)
                    items[i] = {**it, **ev}
                    found = True
                    break
            if not found:
                ev["done"] = False
                items.append(ev)
            save_schedule(items)
            self._json({"ok": True, "cal": schedule_view()})
            return
        if self.path.startswith("/api/schedule/natural"):
            data = self._body_json()
            try:
                event = schedule_tools.parse_natural(data.get("text") or "")
                event.update({"id": secrets.token_hex(5), "done": False,
                              "projectId": str(data.get("projectId") or "")[:40]})
                items = load_schedule()
                conflicts = schedule_conflicts(items, event)
                if conflicts:
                    self._json({"ok": False, "error": "这个时间段与已有日程重叠。", "conflicts": conflicts}, code=409); return
                items.append(event)
                save_schedule(items)
                self._json({"ok": True, "item": event, "cal": schedule_view()})
            except ValueError as error:
                self._json({"ok": False, "error": str(error)}, code=400)
            return
        if self.path.startswith("/api/schedule/plan"):
            data = self._body_json()
            try:
                target = schedule_tools.date_value(data.get("date") or "")
                if target is None:
                    raise ValueError("请先选择有效日期。")
                items = load_schedule()
                if not data.get("apply"):
                    rows = schedule_tools.plan_backlog(items, target.isoformat(),
                                                       data.get("start") or "09:00",
                                                       datetime.now().strftime("%H:%M"))
                    self._json({"ok": True, **rows})
                    return

                expected = data.get("expected")
                if not isinstance(expected, list) or len(expected) > 200:
                    raise ValueError("排期预览已失效，请重新预览。")
                index = {item.get("id"): item for item in items if item.get("id")}
                unique = set()
                planned = []
                for row in expected:
                    if not isinstance(row, dict):
                        raise ValueError("排期预览格式无效，请重新预览。")
                    sid = str(row.get("id") or "")
                    event = index.get(sid)
                    if not sid or sid in unique or event is None or event.get("date") or event.get("done"):
                        raise ValueError("待办已变化，请重新预览后确认。")
                    unique.add(sid)
                    estimate = max(15, min(240, int(event.get("estimate") or 30)))
                    start_min, end_min = schedule_tools.time_minutes(row.get("start")), schedule_tools.time_minutes(row.get("end"))
                    if (schedule_tools.date_value(row.get("date")) != target
                            or start_min is None or end_min is None or end_min <= start_min
                            or end_min - start_min != estimate
                            or int(row.get("estimate") or 0) != estimate):
                        raise ValueError("排期预览内容无效，请重新预览。")
                    if target == date.today() and start_min < schedule_tools.time_minutes(datetime.now().strftime("%H:%M")):
                        raise ValueError("预览中的时间已经过去，请重新预览。")
                    planned.append({"id": sid, "title": str(event.get("title") or ""), "date": target.isoformat(),
                                    "start": str(row["start"]), "end": str(row["end"]), "estimate": estimate})
                projected = [item for item in items if item.get("id") not in unique]
                for move in planned:
                    candidate = {**index[move["id"]], **move, "kind": "event"}
                    conflicts = schedule_conflicts(projected, candidate)
                    if conflicts:
                        self._json({"ok": False, "error": "日程已变化，排期存在冲突，请重新预览。", "conflicts": conflicts}, code=409); return
                    projected.append(candidate)
                for move in planned:
                    event = index[move["id"]]
                    event.update({k: move[k] for k in ("date", "start", "end", "estimate")})
                    event["kind"] = "event"
                save_schedule(items)
                self._json({"ok": True, "items": planned, "skipped": [], "cal": schedule_view()})
            except (TypeError, ValueError) as error:
                self._json({"ok": False, "error": str(error)}, code=400)
            return
        if self.path.startswith("/api/schedule/import-ics"):
            data = self._body_json()
            try:
                text = data.get("ics") or ""
                imported = schedule_tools.parse_ics(text)
                if len(imported) > 200:
                    raise ValueError("一次最多导入 200 条日程，请分批导入。")
                items = load_schedule()
                for event in imported:
                    event["id"] = secrets.token_hex(5)
                    event["done"] = False
                    items.append(event)
                save_schedule(items)
                self._json({"ok": True, "count": len(imported), "cal": schedule_view()})
            except ValueError as error:
                self._json({"ok": False, "error": str(error)}, code=400)
            return
        if self.path.startswith("/api/schedule/resize"):
            data = self._body_json()
            sid = data.get("id")
            items = load_schedule()
            event = next((item for item in items if item.get("id") == sid), None)
            if not event:
                self._json({"ok": False, "error": "没找到这条日程"}, code=404); return
            occurrence_date = data.get("occurrenceDate")
            repeating_instance = bool(event.get("repeat"))
            if repeating_instance:
                if not occurrence_date or schedule_tools.date_value(occurrence_date) is None or not schedule_tools.occurrence(event, occurrence_date):
                    self._json({"ok": False, "error": "请从日历中的重复事项实例调整，并确认日期有效。"}, code=400); return
                if "end_date" in data or "date" in data:
                    self._json({"ok": False, "error": "重复事项可调整单次的开始和结束时间；跨日范围请编辑整条事项。"}, code=400); return
                candidate = dict(event, date=occurrence_date, repeat="", repeatDays=[], repeatUntil="", done=False, doneDates=[])
                candidate.pop("end_date", None)
                candidate["id"] = secrets.token_hex(5)
            else:
                candidate = dict(event)
            if "date" in data and str(data.get("date") or ""):
                if not schedule_tools.date_value(data["date"]):
                    self._json({"ok": False, "error": "日期格式无效。"}, code=400); return
                candidate["date"] = str(data["date"])
            if "end_date" in data:
                ed = str(data.get("end_date") or "")
                if ed and not schedule_tools.date_value(ed):
                    self._json({"ok": False, "error": "结束日期格式无效。"}, code=400); return
                if ed and (not candidate.get("date") or ed < candidate["date"]):
                    self._json({"ok": False, "error": "结束日期不能早于开始日期。"}, code=400); return
                candidate["end_date"] = ed
            for field in ("start", "end"):
                if field in data:
                    value = str(data.get(field) or "")
                    if value and schedule_tools.time_minutes(value) is None:
                        self._json({"ok": False, "error": "时间格式无效。"}, code=400); return
                    candidate[field] = value
            if candidate.get("start") and candidate.get("end") and candidate["end"] <= candidate["start"]:
                self._json({"ok": False, "error": "结束时间必须晚于开始时间；跨午夜请拆成两条日程。"}, code=400); return
            if "estimate" in data:
                try:
                    estimate = int(data["estimate"])
                except (TypeError, ValueError):
                    self._json({"ok": False, "error": "预计分钟必须是整数。"}, code=400); return
                if not 0 <= estimate <= 1440:
                    self._json({"ok": False, "error": "预计分钟范围应为 0–1440。"}, code=400); return
                candidate["estimate"] = estimate
            conflict_items = [item for item in items if item.get("id") != sid] if repeating_instance else items
            conflicts = schedule_conflicts(conflict_items, candidate)
            if conflicts:
                self._json({"ok": False, "error": "调整后的时段与已有日程重叠。", "conflicts": conflicts}, code=409); return
            if repeating_instance:
                schedule_tools.mark_done(event, occurrence_date, True)
                items.append(candidate)
            else:
                event.update(candidate)
            save_schedule(items)
            self._json({"ok": True, "cal": schedule_view()})
            return
        if self.path.startswith("/api/schedule/move"):
            data = self._body_json()
            sid = data.get("id")
            newd = (data.get("date") or "").strip()
            if not sid or not newd:
                self._json({"ok": False, "error": "缺少 id 或日期"}, code=400); return
            if not schedule_tools.date_value(newd):
                self._json({"ok": False, "error": "日期格式无效"}, code=400); return
            items = load_schedule()
            hit = False
            for i, e in enumerate(items):
                if e.get("id") != sid:
                    continue
                occurrence_date = data.get("occurrenceDate")
                if e.get("repeat") and occurrence_date:
                    if schedule_tools.date_value(occurrence_date) is None or not schedule_tools.occurrence(e, occurrence_date):
                        self._json({"ok": False, "error": "重复事项日期无效。"}, code=400); return
                    moved = dict(e)
                    schedule_tools.mark_done(e, occurrence_date, True)
                    moved.update({"id": secrets.token_hex(5), "date": newd, "repeat": "", "repeatDays": [],
                                  "repeatUntil": "", "done": False, "doneDates": []})
                    moved.pop("end_date", None)
                    if data.get("start") is not None and e.get("start") and e.get("end"):
                        try:
                            moved["start"], moved["end"] = schedule_tools.set_end_from_start(e.get("start"), e.get("end"), data.get("start"))
                        except ValueError as error:
                            self._json({"ok": False, "error": str(error)}, code=400); return
                    elif data.get("start") is not None:
                        moved["start"] = str(data.get("start") or "").strip()
                        if moved["start"] and schedule_tools.time_minutes(moved["start"]) is None:
                            self._json({"ok": False, "error": "开始时间格式无效。"}, code=400); return
                        if data.get("end"):
                            moved["end"] = str(data["end"]).strip()
                            if schedule_tools.time_minutes(moved["end"]) is None or schedule_tools.time_minutes(moved["end"]) <= schedule_tools.time_minutes(moved["start"]):
                                self._json({"ok": False, "error": "结束时间必须晚于开始时间。"}, code=400); return
                    conflict = schedule_conflicts(items, moved)
                    if conflict:
                        self._json({"ok": False, "error": "该时段与已有日程重叠。", "conflicts": conflict}, code=409); return
                    items.append(moved)
                    hit = True
                    break
                old = (e.get("date") or "").strip()
                if e.get("end_date") and old:
                    try:
                        delta = date.fromisoformat(newd) - date.fromisoformat(old)
                        e["end_date"] = (date.fromisoformat(e["end_date"]) + delta).isoformat()
                    except Exception:
                        pass
                candidate = dict(e, date=newd)
                if data.get("start") is not None:
                    next_start = str(data.get("start") or "").strip()
                    if next_start and schedule_tools.time_minutes(next_start) is None:
                        self._json({"ok": False, "error": "开始时间格式无效。"}, code=400); return
                    if e.get("start") and e.get("end") and next_start:
                        try:
                            candidate["start"], candidate["end"] = schedule_tools.set_end_from_start(e["start"], e["end"], next_start)
                        except ValueError as error:
                            self._json({"ok": False, "error": str(error)}, code=400); return
                    else:
                        candidate["start"] = next_start
                        if data.get("end"):
                            candidate["end"] = str(data["end"]).strip()
                            if schedule_tools.time_minutes(candidate["end"]) is None or schedule_tools.time_minutes(candidate["end"]) <= schedule_tools.time_minutes(next_start):
                                self._json({"ok": False, "error": "结束时间必须晚于开始时间。"}, code=400); return
                conflicts = schedule_conflicts(items, candidate)
                if conflicts:
                    self._json({"ok": False, "error": "该时段与已有日程重叠。", "conflicts": conflicts}, code=409); return
                e.update(candidate)
                hit = True
                break
            if not hit:
                self._json({"ok": False, "error": "没找到这条日程"}, code=404); return
            save_schedule(items)
            self._json({"ok": True, "cal": schedule_view()})
            return
        if self.path.startswith("/api/schedule/postpone"):
            data = self._body_json()
            sid = data.get("id")
            items = load_schedule()
            event = next((item for item in items if item.get("id") == sid), None)
            if not event:
                self._json({"ok": False, "error": "没找到这条日程"}, code=404); return
            occurrence_date = data.get("occurrenceDate") or event.get("date")
            try:
                if event.get("repeat") and data.get("occurrenceDate") and (schedule_tools.date_value(data["occurrenceDate"]) is None or not schedule_tools.occurrence(event, data["occurrenceDate"])):
                    raise ValueError("重复事项日期无效。")
                requested = schedule_tools.date_value(data.get("date"))
                base = schedule_tools.date_value(occurrence_date)
                if requested is None:
                    base = max(base or date.today(), date.today())
                    requested = base + __import__("datetime").timedelta(days=max(1, min(365, int(data.get("days") or 1))))
                if event.get("repeat") and schedule_tools.occurrence(event, occurrence_date):
                    moved = dict(event)
                    schedule_tools.mark_done(event, occurrence_date, True)
                    moved.update({"id": secrets.token_hex(5), "date": requested.isoformat(), "repeat": "", "repeatDays": [],
                                  "repeatUntil": "", "done": False, "doneDates": []})
                    moved.pop("end_date", None)
                    conflict = schedule_conflicts(items, moved)
                    if conflict:
                        self._json({"ok": False, "error": "顺延后的时段与已有日程重叠。", "conflicts": conflict}, code=409); return
                    items.append(moved)
                else:
                    old = schedule_tools.date_value(event.get("date"))
                    if old is None:
                        raise ValueError("这条日程没有有效日期。")
                    delta = requested - old
                    candidate = dict(event, date=requested.isoformat())
                    if event.get("end_date"):
                        end = schedule_tools.date_value(event.get("end_date"))
                        if end:
                            candidate["end_date"] = (end + delta).isoformat()
                    conflict = schedule_conflicts(items, candidate)
                    if conflict:
                        self._json({"ok": False, "error": "顺延后的时段与已有日程重叠。", "conflicts": conflict}, code=409); return
                    event.update(candidate)
                save_schedule(items)
                self._json({"ok": True, "date": requested.isoformat(), "cal": schedule_view()})
            except (TypeError, ValueError) as error:
                self._json({"ok": False, "error": str(error)}, code=400)
            return
        if self.path.startswith("/api/schedule/toggle"):
            data = self._body_json()
            items = load_schedule()
            event = next((item for item in items if item.get("id") == data.get("id")), None)
            if not event:
                self._json({"ok": False, "error": "没找到这条日程"}, code=404); return
            occurrence_date = data.get("occurrenceDate")
            if event.get("repeat"):
                if not occurrence_date:
                    self._json({"ok": False, "error": "请指定要完成的重复日期。"}, code=400); return
                try:
                    schedule_tools.mark_done(event, occurrence_date)
                except ValueError as error:
                    self._json({"ok": False, "error": str(error)}, code=400); return
            else:
                event["done"] = not event.get("done", False)
            save_schedule(items)
            self._json({"ok": True, "cal": schedule_view()})
            return
        if self.path.startswith("/api/schedule/delete"):
            data = self._body_json()
            items = [e for e in load_schedule() if e.get("id") != data.get("id")]
            save_schedule(items)
            self._json({"ok": True, "cal": schedule_view()})
            return
        if self.path.startswith("/api/workbench/project/save"):
            data = self._body_json()
            try:
                project = save_project(data)
                self._json({"ok": True, "project": project, "projects": project_rows()})
            except ValueError as error:
                self._json({"ok": False, "error": str(error)}, code=400)
            return
        if self.path.startswith("/api/workbench/project/delete"):
            data = self._body_json()
            def delete_project(features):
                features["projects"] = [item for item in features["projects"] if item.get("id") != data.get("id")]
                return True
            _feature_mutate(delete_project)
            self._json({"ok": True, "projects": project_rows()})
            return
        if self.path.startswith("/api/workbench/capture/save"):
            data = self._body_json()
            text = " ".join(str(data.get("text") or "").split())
            if not text or len(text) > 2000:
                self._json({"ok": False, "error": "快速收集内容须为 1–2000 字。"}, code=400); return
            row = {"id": secrets.token_hex(5), "text": text, "created": datetime.now().isoformat(timespec="seconds"), "done": False}
            def add_capture(features):
                features["captures"].insert(0, row)
                features["captures"] = features["captures"][:1000]
            _feature_mutate(add_capture)
            self._json({"ok": True, "item": row})
            return
        if self.path.startswith("/api/workbench/capture/update"):
            data = self._body_json()
            action = data.get("action")
            def update_capture(features):
                row = next((item for item in features["captures"] if item.get("id") == data.get("id")), None)
                if not row:
                    raise ValueError("这条收集内容已不存在。")
                if action == "delete":
                    features["captures"].remove(row)
                elif action == "done":
                    row["done"] = not row.get("done", False)
                else:
                    raise ValueError("未知操作。")
                return row
            try:
                row = _feature_mutate(update_capture)
                self._json({"ok": True, "item": row, "captures": load_features()["captures"]})
            except ValueError as error:
                self._json({"ok": False, "error": str(error)}, code=404)
            return
        if self.path.startswith("/api/workbench/settings/save"):
            data = self._body_json()
            def update_settings(features):
                settings = features["settings"]
                if "tokenPeriod" in data:
                    if data["tokenPeriod"] not in ("day", "week", "month"):
                        raise ValueError("Token 统计范围无效。")
                    settings["tokenPeriod"] = data["tokenPeriod"]
                if "monthlyBudget" in data:
                    try:
                        budget = float(data["monthlyBudget"])
                        if not math.isfinite(budget): raise ValueError
                        settings["monthlyBudget"] = max(0.0, min(1_000_000.0, budget))
                    except (TypeError, ValueError): raise ValueError("月预算必须是有效数字。")
                if "modelRates" in data:
                    rates = data["modelRates"]
                    if not isinstance(rates, dict) or len(rates) > 100:
                        raise ValueError("模型单价配置无效。")
                    cleaned = {}
                    for model, row in rates.items():
                        if not isinstance(row, dict): continue
                        values = {}
                        for key in ("input", "output", "cacheRead", "cacheWrite"):
                            amount = float(row.get(key) or 0)
                            if not math.isfinite(amount) or amount < 0: raise ValueError("模型单价必须是有限的非负数字。")
                            values[key] = min(100_000.0, amount)
                        cleaned[str(model)[:100]] = values
                    settings["modelRates"] = cleaned
                if "darkMode" in data:
                    if type(data["darkMode"]) is not bool: raise ValueError("深色模式开关无效。")
                    settings["darkMode"] = data["darkMode"]
                if "notifications" in data:
                    if type(data["notifications"]) is not bool: raise ValueError("通知开关无效。")
                    settings["notifications"] = data["notifications"]
                if "quickLinks" in data:
                    links = data["quickLinks"]
                    if not isinstance(links, list) or len(links) > 30: raise ValueError("快捷链接最多 30 个。")
                    settings["quickLinks"] = [{"name": " ".join(str(x.get("name") or "").split())[:40], "url": _safe_web_url(x.get("url"))}
                                               for x in links if isinstance(x, dict) and x.get("name")]
                return settings
            try:
                settings = _feature_mutate(update_settings)
                self._json({"ok": True, "settings": settings})
            except (ValueError, TypeError) as error:
                self._json({"ok": False, "error": str(error)}, code=400)
            return
        if self.path.startswith("/api/workbench/focus"):
            data = self._body_json()
            try:
                minutes = int(data.get("minutes") or 0)
                if not 1 <= minutes <= 300 or data.get("kind", "focus") not in ("focus", "break"):
                    raise ValueError("专注时长须为 1–300 分钟。")
                row = {"id": secrets.token_hex(5), "minutes": minutes, "kind": data.get("kind", "focus"),
                       "created": datetime.now().isoformat(timespec="seconds")}
                def add_focus(features):
                    features["focusSessions"].insert(0, row)
                    features["focusSessions"] = features["focusSessions"][:500]
                _feature_mutate(add_focus)
                self._json({"ok": True, "item": row})
            except (TypeError, ValueError) as error:
                self._json({"ok": False, "error": str(error)}, code=400)
            return
        if self.path.startswith("/api/backup/create"):
            try:
                result = workbench_store.backup(ROOT, DATA_DIR, BACKUP_DIR, SETTINGS_FILE)
                self._json({"ok": True, "backup": result})
            except OSError as error:
                self._json({"ok": False, "error": "备份写入失败：" + str(error)}, code=500)
            return
        if self.path.startswith("/api/backup/restore"):
            data = self._body_json()
            try:
                count = workbench_store.restore(ROOT, BACKUP_DIR, str(data.get("name") or ""))
                self._json({"ok": True, "restored": count})
            except (OSError, ValueError, zipfile.BadZipFile, json.JSONDecodeError) as error:
                self._json({"ok": False, "error": str(error) or "备份恢复失败。"}, code=400)
            return
        token_path = self.path.split("?", 1)[0]
        if token_path in ("/api/token/records/save", "/api/token/record/save", "/api/ledger/save"):
            data = self._body_json()
            try:
                record, records = save_token_record(data, mode="manual")
                self._json({"ok": True, "record": record, "records": records, "ledger": records})
            except (TypeError, ValueError) as error:
                self._json({"ok": False, "error": str(error)}, code=400)
            return
        if token_path in ("/api/token/records/delete", "/api/token/record/delete", "/api/ledger/delete"):
            data = self._body_json()
            try:
                records = delete_token_record(data.get("id"))
                self._json({"ok": True, "records": records, "ledger": records})
            except ValueError as error:
                self._json({"ok": False, "error": str(error)}, code=404)
            return
        if token_path in ("/api/token/records/import", "/api/token/record/import"):
            data = self._body_json()
            try:
                records, added, updated = import_token_records(data)
                self._json({"ok": True, "added": added, "updated": updated,
                            "records": records, "ledger": records})
            except (TypeError, ValueError) as error:
                self._json({"ok": False, "error": str(error)}, code=400)
            return
        if self.path.startswith("/api/token/save"):
            data = self._body_json()
            today = date.today().isoformat()
            tokens = load_tokens()
            tin = int(data.get("tokenIn") or 0); tout = int(data.get("tokenOut") or 0)
            cur = tokens.get(today, {})
            tokens[today] = {
                "tokenIn": tin, "tokenOut": tout, "tokensTotal": tin + tout,
                "cost": data.get("cost", cur.get("cost", 0)),
            }
            save_json(TOKENS_FILE, tokens)
            self._json({"ok": True, "today": tokens[today]})
            return
        if self.path.startswith('/api/news/'):
            action = self.path.split('?', 1)[0].removeprefix('/api/news/')
            data = self._body_json()
            try:
                if not isinstance(data, dict):
                    raise ValueError('请提交有效的资讯配置。')
                if action == 'settings':
                    rules = news_rules(data, save=True)
                    result = {'ok': True, 'newsSettings': rules}
                elif action in ('preview', 'refresh'):
                    result = refresh_news(data if action == 'preview' else None)
                elif action == 'read':
                    result = mark_news(data.get('id'), data.get('status', 'done'))
                elif action == 'batch':
                    raw_ids = data.get('ids', [])
                    if not isinstance(raw_ids, list): raise ValueError('批量文章列表格式无效。')
                    ids = list(dict.fromkeys(str(value)[:80] for value in raw_ids if isinstance(value, str)))[:500]
                    status = data.get('status', 'done')
                    if not ids or status not in ('inbox', 'done'): raise ValueError('请选择文章和阅读状态。')
                    with _news_write_lock:
                        items = news_history(); previous = []; wanted = set(ids)
                        for item in items:
                            if item.get('id') in wanted and item.get('status') != status:
                                previous.append({'id': item.get('id'), 'status': item.get('status', 'inbox')})
                                item['status'] = status
                        write_news_json(NEWS_FILE, items)
                    result = {'ok': True, 'count': len(previous), 'undo': previous, 'status': status}
                elif action == 'undo':
                    previous = data.get('items')
                    if not isinstance(previous, list) or len(previous) > 500: raise ValueError('撤销记录无效。')
                    with _news_write_lock:
                        items = news_history(); changes = {str(row.get('id')): row.get('status') for row in previous if isinstance(row, dict) and row.get('status') in ('inbox', 'done')}
                        changed = 0
                        for item in items:
                            if item.get('id') in changes:
                                item['status'] = changes[item['id']]; changed += 1
                        write_news_json(NEWS_FILE, items)
                    result = {'ok': True, 'count': changed}
                elif action == 'to-task':
                    with _news_write_lock:
                        article = next((row for row in news_history() if row.get('id') == data.get('id')), None)
                    if not article: raise ValueError('这篇文章已不存在。')
                    title = ' '.join(str(article.get('title') or '').split())[:60]
                    note = (str(article.get('source') or '') + ' 原文：' + str(article.get('url') or ''))[:200]
                    event = {'id': secrets.token_hex(5), 'title': '阅读：' + title[:54], 'date': str(data.get('date') or '')[:10],
                             'kind': 'point', 'priority': 'mid', 'done': False, 'note': note,
                             'projectId': str(data.get('projectId') or '')[:40]}
                    schedule = load_schedule(); schedule.append(event); save_schedule(schedule)
                    result = {'ok': True, 'item': event}
                elif action == 'topic/save':
                    result = {'ok': True, 'topic': save_topic(data), 'topics': load_features()['topics']}
                elif action == 'topic/delete':
                    def remove_topic(features): features['topics'] = [row for row in features['topics'] if row.get('id') != data.get('id')]
                    _feature_mutate(remove_topic); result = {'ok': True, 'topics': load_features()['topics']}
                elif action == 'topic/refresh':
                    result = refresh_topic(str(data.get('id') or ''))
                else:
                    self._json({'ok': False, 'error': '未知资讯操作'}, code=404)
                    return
            except ValueError as error:
                self._json({'ok': False, 'error': str(error)}, code=400)
            except BlockingIOError as error:
                self._json({'ok': False, 'error': str(error)}, code=409)
            except OSError:
                self._json({'ok': False, 'error': '读写资讯数据失败，请检查目录是否可写。'}, code=500)
            else:
                self._json(result, code=200 if result['ok'] else 502)
            return
        if self.path.startswith("/api/open/book"):
            data = self._body_json()
            name = (data.get("name") or "").strip()
            target = None
            for base in [_olib_download_dir(), DOWNLOAD_DIR]:
                cand = base / Path(name).name
                if cand.exists():
                    target = cand
                    break
            if not target:
                self._json({"ok": False, "error": "文件不存在"}, code=404); return
            try:
                import os
                os.startfile(str(target))
                self._json({"ok": True})
            except Exception:
                self._json({"ok": False, "error": "无法打开本地书籍，请检查默认阅读器。"}, code=500)
            return
        if self.path.startswith("/api/open/olib"):
            try:
                if OLIB_EXE.exists():
                    subprocess.Popen([str(OLIB_EXE)], cwd=str(OLIB_EXE.parent))
                    self._json({"ok": True})
                else:
                    self._json({"ok": False, "error": "没找到本机 olib 程序。"}, code=404)
            except Exception:
                self._json({"ok": False, "error": "无法启动本机 olib 程序。"}, code=500)
            return
        if self.path.startswith("/api/book/search"):
            data = self._body_json()
            q = (data.get("q") or "").strip()
            limit = int(data.get("limit") or 12)
            self._json(_olib_search(q, limit))
            return
        if self.path.startswith("/api/book/download"):
            data = self._body_json()
            r = _olib_download(data.get("id"), data.get("hash"), data.get("title"), data.get("extension"))
            if r.get("ok"):
                try:
                    r["data"] = collect()
                except Exception:
                    pass
            self._json(r, code=200 if r.get("ok") else 500)
            return
        self.send_response(404); self.end_headers()


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        ensure_data()
        threading.Thread(target=scheduler_loop, daemon=True).start()
        print(f"纯网页工作台 http://127.0.0.1:{PORT}/  (Ctrl+C 退出，数据在 数据/ 目录)")
        server.serve_forever()
