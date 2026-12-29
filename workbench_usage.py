"""Read-only OpenCode token aggregates; never returns prompts or writes ledger rows.

The workbench treats this module as the ``sourceId=opencode`` adapter.  It may
read the current OpenCode SQLite schema (new ``session_message`` first, old
``message`` as fallback), but its result stays an in-memory aggregate.  A
future source adapter should expose the same date/model/token fields and must
not persist snapshots, otherwise a refresh could be counted twice.
"""
from datetime import date, datetime, timedelta
from pathlib import Path
import json
import os
import sqlite3
import subprocess
import threading
import time


_lock = threading.Lock()
_cache = {"at": 0.0, "data": None}
SOURCE_ID = "opencode"
SOURCE_MODE = "auto"


def _candidates():
    configured = os.environ.get("OPENCODE_DB", "").strip()
    if configured:
        yield Path(configured)
    home = Path.home()
    yield home / ".local" / "share" / "opencode" / "opencode.db"
    local_value = os.environ.get("LOCALAPPDATA", "").strip()
    if local_value:
        local = Path(local_value)
        yield local / "opencode" / "opencode.db"


def _db_paths():
    for candidate in _candidates():
        yield candidate


def _empty():
    return {"available": False, "days": [], "byModel": {}, "todayFresh": 0,
            "monthFresh": 0, "monthCost": 0.0, "totalFresh": 0, "error": ""}


def _columns(con, table):
    return {row[1] for row in con.execute(f"PRAGMA table_info({table})")}


def _read(path: Path):
    try:
        if not path.is_file():
            return None
        con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            con.execute("PRAGMA query_only=ON")
            start = date.today() - timedelta(days=92)
            start_ms = int(datetime.combine(start, datetime.min.time()).timestamp() * 1000)
            new_columns = _columns(con, "session_message")
            if {"time_created", "data", "session_id", "type"}.issubset(new_columns):
                rows = list(con.execute("SELECT time_created,session_id,json_extract(data,'$.model.id'),json_extract(data,'$.model.providerID'),json_extract(data,'$.tokens.input'),json_extract(data,'$.tokens.output'),json_extract(data,'$.tokens.cache.read'),json_extract(data,'$.tokens.cache.write'),json_extract(data,'$.tokens.total'),json_extract(data,'$.cost') FROM session_message WHERE time_created>=? AND type='assistant' AND json_valid(data)=1 AND json_type(data,'$.tokens')='object'", (start_ms,)))
                if rows:
                    return _aggregate(rows)
            old_columns = _columns(con, "message")
            if not {"time_created", "data", "session_id"}.issubset(old_columns):
                return None
            rows = con.execute("SELECT time_created,session_id,json_extract(data,'$.modelID'),json_extract(data,'$.providerID'),json_extract(data,'$.tokens.input'),json_extract(data,'$.tokens.output'),json_extract(data,'$.tokens.cache.read'),json_extract(data,'$.tokens.cache.write'),json_extract(data,'$.tokens.total'),json_extract(data,'$.cost') FROM message WHERE time_created>=? AND json_valid(data)=1 AND json_extract(data,'$.role')='assistant' AND json_type(data,'$.tokens')='object'", (start_ms,))
            return _aggregate(list(rows))
        finally:
            con.close()
    except (OSError, sqlite3.Error, ValueError):
        return None


def _aggregate(rows):
    by_day, sessions = {}, set()
    for stamp, session_id, model_id, provider_id, input_n, output_n, cache_read, cache_write, total_n, cost_n in rows:
        try:
            local_day = datetime.fromtimestamp(float(stamp) / 1000).date().isoformat()
            tin, tout = int(input_n or 0), int(output_n or 0)
            read, write = int(cache_read or 0), int(cache_write or 0)
            total = int(total_n or tin + tout)
            fresh = max(0, tin - read) + tout
            cost = float(cost_n or 0)
            model = str(model_id or "unknown")
            provider = str(provider_id or "")
            row = by_day.setdefault(local_day, {"date": local_day, "tin": 0, "tout": 0, "cacheR": 0, "cacheW": 0, "fresh": 0, "total": 0, "cost": 0.0, "turns": 0, "byModel": {}})
            row["tin"] += tin; row["tout"] += tout; row["cacheR"] += read; row["cacheW"] += write
            row["fresh"] += fresh; row["total"] += total; row["cost"] += cost; row["turns"] += 1
            key = provider + "\x1f" + model
            model_row = row["byModel"].setdefault(key, {"tin": 0, "tout": 0, "cacheR": 0, "cacheW": 0, "fresh": 0, "total": 0, "cost": 0.0, "turns": 0, "provider": provider, "model": model})
            for field, value in (("tin", tin), ("tout", tout), ("cacheR", read), ("cacheW", write), ("fresh", fresh), ("total", total), ("cost", cost)):
                model_row[field] += value
            model_row["turns"] += 1
            sessions.add(session_id)
        except (TypeError, ValueError, OverflowError):
            continue
    today = date.today().isoformat()
    month = today[:7]
    days = sorted(by_day.values(), key=lambda row: row["date"])
    for row in days:
        row["byModel"] = {key: {**value, "cost": round(value["cost"], 6)} for key, value in row["byModel"].items()}
        row["cost"] = round(row["cost"], 6)
    month_rows = [row for row in days if row["date"].startswith(month)]
    aggregate = {}
    for row in days:
        for model, value in row["byModel"].items():
            dest = aggregate.setdefault(model, {"tin": 0, "tout": 0, "cacheR": 0, "cacheW": 0, "fresh": 0, "total": 0, "cost": 0.0, "turns": 0, "provider": value["provider"], "model": value["model"]})
            for field in ("tin", "tout", "cacheR", "cacheW", "fresh", "total", "cost", "turns"):
                dest[field] += value[field]
    return {"available": True, "days": days, "byModel": aggregate,
            "todayFresh": by_day.get(today, {}).get("fresh", 0),
            "monthFresh": sum(row["fresh"] for row in month_rows),
            "monthCost": round(sum(row["cost"] for row in month_rows), 6),
            "totalFresh": sum(row["fresh"] for row in days), "sessions": len(sessions), "error": ""}


_WSL_QUERY = r'''import json, sqlite3, sys
from pathlib import Path
path = str(Path(sys.argv[1]).expanduser())
start = int(sys.argv[2])
con = sqlite3.connect("file:" + path + "?mode=ro", uri=True, timeout=3)
con.execute("PRAGMA query_only=ON")
try:
    new_columns = {row[1] for row in con.execute("PRAGMA table_info(session_message)")}
    if {"time_created", "session_id", "data", "type"}.issubset(new_columns):
        rows = list(con.execute("SELECT time_created,session_id,json_extract(data,'$.model.id'),json_extract(data,'$.model.providerID'),json_extract(data,'$.tokens.input'),json_extract(data,'$.tokens.output'),json_extract(data,'$.tokens.cache.read'),json_extract(data,'$.tokens.cache.write'),json_extract(data,'$.tokens.total'),json_extract(data,'$.cost') FROM session_message WHERE time_created>=? AND type='assistant' AND json_valid(data)=1 AND json_type(data,'$.tokens')='object'", (start,)))
        if rows:
            print(json.dumps(rows, separators=(",", ":")))
            raise SystemExit(0)
    old_columns = {row[1] for row in con.execute("PRAGMA table_info(message)")}
    if not {"time_created", "session_id", "data"}.issubset(old_columns):
        raise SystemExit(2)
    rows = con.execute("SELECT time_created,session_id,json_extract(data,'$.modelID'),json_extract(data,'$.providerID'),json_extract(data,'$.tokens.input'),json_extract(data,'$.tokens.output'),json_extract(data,'$.tokens.cache.read'),json_extract(data,'$.tokens.cache.write'),json_extract(data,'$.tokens.total'),json_extract(data,'$.cost') FROM message WHERE time_created>=? AND json_valid(data)=1 AND json_extract(data,'$.role')='assistant' AND json_type(data,'$.tokens')='object'", (start,))
    print(json.dumps(list(rows), separators=(",", ":")))
finally:
    con.close()
'''


def _read_wsl(start_ms):
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        distro = os.environ.get("OPENCODE_WSL_DISTRO", "").strip()
        db_path = os.environ.get("OPENCODE_WSL_DB_PATH", "~/.local/share/opencode/opencode.db").strip()
        command = ["wsl.exe"]
        if distro:
            command.extend(["-d", distro])
        command.extend(["--", "python3", "-c", _WSL_QUERY, db_path, str(start_ms)])
        result = subprocess.run(command,
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=12, creationflags=flags, check=False)
        if result.returncode != 0:
            return None
        return _aggregate(json.loads(result.stdout))
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError):
        return None


def get(force=False):
    with _lock:
        if not force and _cache["data"] is not None and time.monotonic() - _cache["at"] < 60:
            return _cache["data"]
        data = None
        start = date.today() - timedelta(days=92)
        start_ms = int(datetime.combine(start, datetime.min.time()).timestamp() * 1000)
        for path in _db_paths():
            data = _read(path)
            if data is not None:
                break
        if data is None and os.name == "nt":
            data = _read_wsl(start_ms)
        if data is None:
            data = _empty()
        _cache.update(at=time.monotonic(), data=data)
        return data
