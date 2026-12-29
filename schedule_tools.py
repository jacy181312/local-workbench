"""Pure schedule helpers: recurrence, natural language and iCalendar."""
import calendar
import re
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


WEEKDAYS = {'一': 0, '二': 1, '三': 2, '四': 3, '五': 4, '六': 5, '日': 6, '天': 6}
ICS_WEEKDAYS = {'MO': 0, 'TU': 1, 'WE': 2, 'TH': 3, 'FR': 4, 'SA': 5, 'SU': 6}
ICS_BYDAY = {value: key for key, value in ICS_WEEKDAYS.items()}

_WINDOWS_TZID_ALIASES = {
    'China Standard Time': {'Asia/Shanghai', 'Asia/Chongqing', 'Asia/Harbin'},
    'Tokyo Standard Time': {'Asia/Tokyo'},
    'Korea Standard Time': {'Asia/Seoul'},
    'Singapore Standard Time': {'Asia/Singapore'},
    'India Standard Time': {'Asia/Kolkata', 'Asia/Calcutta'},
    'GMT Standard Time': {'Europe/London'},
    'W. Europe Standard Time': {'Europe/Berlin', 'Europe/Amsterdam', 'Europe/Rome', 'Europe/Paris'},
    'Eastern Standard Time': {'America/New_York', 'America/Toronto', 'America/Detroit'},
    'Central Standard Time': {'America/Chicago', 'America/Winnipeg'},
    'Mountain Standard Time': {'America/Denver', 'America/Edmonton'},
    'Pacific Standard Time': {'America/Los_Angeles', 'America/Vancouver'},
}


def _same_as_windows_local(zone_name):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r'SYSTEM\CurrentControlSet\Control\TimeZoneInformation') as key:
            local_key = winreg.QueryValueEx(key, 'TimeZoneKeyName')[0]
        return zone_name == local_key or zone_name in _WINDOWS_TZID_ALIASES.get(local_key, set())
    except (ImportError, OSError, ValueError):
        return False


def date_value(value):
    text = str(value or '')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
        return None
    try:
        return date.fromisoformat(text)
    except (ValueError, TypeError):
        return None


def occurrence(ev, day):
    """Return the recurrence date occupying day, or None if it does not occur."""
    target, start = date_value(day), date_value(ev.get('date'))
    if target is None or start is None or target < start:
        return None
    repeat = ev.get('repeat') or ''
    until = date_value(ev.get('repeatUntil') or ev.get('repeat_until'))
    if until and target > until:
        return None
    if not repeat:
        end = date_value(ev.get('end_date')) or start
        return start.isoformat() if start <= target <= end else None
    delta = (target - start).days
    if repeat == 'daily':
        valid = True
    elif repeat == 'weekdays':
        valid = target.weekday() < 5
    elif repeat == 'weekly':
        weekdays = ev.get('repeatDays') or ev.get('repeat_days') or []
        valid = target.weekday() in weekdays if weekdays else delta % 7 == 0
    elif repeat == 'monthly':
        valid = target.day == min(start.day, calendar.monthrange(target.year, target.month)[1])
    elif repeat == 'yearly':
        valid = target.month == start.month and target.day == min(start.day, calendar.monthrange(target.year, start.month)[1])
    else:
        valid = False
    return target.isoformat() if valid else None


def done_on(ev, day):
    source_day = occurrence(ev, day)
    if not source_day:
        return False
    if ev.get('repeat'):
        saved = ev.get('doneDates') or ev.get('done_dates')
        if saved is not None:
            return source_day in saved
        # Legacy recurring rows stored one global flag. Keep that flag on its
        # anchor occurrence only so it cannot silently complete future days.
        return source_day == str(ev.get('date') or '')[:10] and bool(ev.get('done'))
    return bool(ev.get('done'))


def occurrence_item(ev, day):
    source_day = occurrence(ev, day)
    if not source_day:
        return None
    item = dict(ev)
    item['done'] = done_on(ev, day)
    item['occurrenceDate'] = source_day
    return item


def mark_done(ev, day, done=None):
    source_day = occurrence(ev, day)
    if not source_day:
        raise ValueError('这个日期没有该日程。')
    value = not done_on(ev, source_day) if done is None else bool(done)
    if ev.get('repeat'):
        saved = ev.get('doneDates') or ev.get('done_dates')
        dates = set(saved or [])
        if saved is None and ev.get('done') and str(ev.get('date') or '')[:10] == source_day:
            dates.add(source_day)
        if value:
            dates.add(source_day)
        else:
            dates.discard(source_day)
        ev.pop('done_dates', None)
        ev['doneDates'] = sorted(dates)
        ev['done'] = False
    else:
        ev['done'] = value
    return value


def overdue_occurrences(items, today):
    """Return one latest incomplete occurrence per past series/item."""
    current = date_value(today) or date.today()
    out = []
    for ev in items:
        if ev.get('kind') == 'anniversary':
            continue
        if ev.get('repeat'):
            for offset in range(1, 367):
                day = current - timedelta(days=offset)
                if occurrence(ev, day.isoformat()):
                    if not done_on(ev, day.isoformat()):
                        item = occurrence_item(ev, day.isoformat())
                        item['occurrenceDate'] = day.isoformat()
                        out.append(item)
                    break
            continue
        start = date_value(ev.get('date'))
        end = date_value(ev.get('end_date')) or start
        if start and end and end < current and not ev.get('done'):
            item = dict(ev)
            item['occurrenceDate'] = start.isoformat()
            out.append(item)
    return sorted(out, key=lambda item: (item.get('occurrenceDate') or item.get('date') or '', item.get('start') or '99:99'))


def time_minutes(value):
    match = re.fullmatch(r'(\d{1,2}):(\d{2})', str(value or ''))
    if not match:
        return None
    hour, minute = map(int, match.groups())
    return hour * 60 + minute if hour < 24 and minute < 60 else None


def set_end_from_start(start, end, new_start):
    old_start, old_end, moved_start = map(time_minutes, (start, end, new_start))
    if old_start is None or old_end is None or moved_start is None:
        return '', ''
    duration = old_end - old_start
    if duration <= 0 or moved_start + duration >= 24 * 60:
        raise ValueError('移动后的时间段会跨到第二天，请先调整原时间段。')
    return new_start, f'{(moved_start + duration) // 60:02}:{(moved_start + duration) % 60:02}'


def plan_backlog(items, day, start='09:00', now=None):
    """Build a non-mutating, conflict-free plan for dated backlog items."""
    target = date_value(day)
    cursor = time_minutes(start)
    if target is None or cursor is None:
        raise ValueError('请先选择有效日期和开始时间。')
    if target == date.today() and now is not None:
        current = time_minutes(now)
        if current is not None:
            cursor = max(cursor, current)
    cursor = ((cursor + 4) // 5) * 5
    busy = []
    for event in items:
        if not occurrence(event, target.isoformat()) or done_on(event, target.isoformat()):
            continue
        left, right = time_minutes(event.get('start')), time_minutes(event.get('end'))
        if left is not None and (right is None or right <= left):
            try:
                right = left + max(15, min(240, int(event.get('estimate') or 30)))
            except (TypeError, ValueError):
                right = left + 30
        if left is not None and right is not None and right > left:
            busy.append((left, right))
    busy.sort()
    tasks = sorted((event for event in items if not event.get('date') and not event.get('done')),
                   key=lambda event: (0 if event.get('priority') == 'high' else 1 if event.get('priority') == 'mid' else 2,
                                      event.get('deadline') or '9999-99-99', event.get('title') or ''))
    placed, skipped = [], []
    for event in tasks:
        try:
            duration = max(15, min(240, int(event.get('estimate') or 30)))
        except (TypeError, ValueError):
            duration = 30
        slot = cursor
        for left, right in busy:
            if slot + duration <= left:
                break
            if slot < right and slot + duration > left:
                slot = ((right + 9) // 5) * 5
        if slot + duration > 22 * 60:
            skipped.append({'id': event.get('id'), 'title': event.get('title', ''), 'estimate': duration})
            continue
        row = {'id': event.get('id'), 'title': event.get('title', ''), 'date': target.isoformat(),
               'start': f'{slot // 60:02}:{slot % 60:02}',
               'end': f'{(slot + duration) // 60:02}:{(slot + duration) % 60:02}', 'estimate': duration}
        placed.append(row)
        busy.append((slot, slot + duration))
        busy.sort()
        cursor = ((slot + duration + 9) // 5) * 5
    return {'items': placed, 'skipped': skipped, 'start': f'{cursor // 60:02}:{cursor % 60:02}'}


def _next_weekday(today, weekday, mode):
    days = (weekday - today.weekday()) % 7
    if mode == 'next' and days == 0:
        days = 7
    return today + timedelta(days=days)


_CN_NUM_CHARS = '零〇一二两三四五六七八九十百廿卅'
_NATURAL_NUMBER = rf'(?:\d{{1,2}}|[{_CN_NUM_CHARS}]+)'


def _natural_number(value):
    """Convert a small Arabic or Chinese numeral used in a time phrase."""
    text = str(value or '').strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    digits = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3,
              '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
    if text == '廿':
        return 20
    if text == '卅':
        return 30
    total = 0
    section = 0
    for char in text:
        if char in digits:
            section += digits[char]
        elif char == '十':
            total += (section or 1) * 10
            section = 0
        elif char == '百':
            total += (section or 1) * 100
            section = 0
        elif char == '廿':
            total += 20
        elif char == '卅':
            total += 30
        else:
            return None
    return total + section


_CLOCK_RE = re.compile(
    rf'(?<![\d{_CN_NUM_CHARS}])(?P<period>上午|早上|早晨|中午|下午|傍晚|晚上|凌晨|今晚|今早|今晨)?\s*'
    rf'(?P<hour>{_NATURAL_NUMBER})\s*'
    rf'(?:(?:[:：]\s*(?P<colon>{_NATURAL_NUMBER}))|(?:点\s*(?:(?P<zh>{_NATURAL_NUMBER})\s*分?|(?P<half>半)?))|(?:时\s*(?:(?P<shi>{_NATURAL_NUMBER})\s*分?|(?P<shihalf>半)?)))'
)
_TIME_HINT_RE = re.compile(rf'(?:\d{{1,2}}\s*[:：]\s*\d{{1,2}}|[{_CN_NUM_CHARS}\d]+\s*(?:点|时))')
_DURATION_RE = re.compile(
    rf'(?:(?:持续|用时|耗时|预计|大约)\s*)?(?P<amount>半|\d+(?:\.\d+)?|[{_CN_NUM_CHARS}]+)\s*'
    rf'(?P<unit>小时|小時|h)(?:\s*(?P<minutes>{_NATURAL_NUMBER})\s*(?:分钟|分鐘|min))?|'
    rf'(?:(?:持续|用时|耗时|预计|大约)\s*)?(?P<onlyminutes>{_NATURAL_NUMBER})\s*(?:分钟|分鐘|min)', re.I
)


def _clock_values(text):
    found = []
    for match in _CLOCK_RE.finditer(text):
        groups = match.groupdict()
        hour = _natural_number(groups['hour'])
        if hour is None:
            continue
        minute_text = groups['colon'] or groups['zh'] or groups['shi']
        minute = _natural_number(minute_text) if minute_text else 30 if groups['half'] or groups['shihalf'] else 0
        if minute is None:
            continue
        period = groups['period'] or ''
        if minute > 59 or hour > 23:
            continue
        if period in ('下午', '傍晚', '晚上', '今晚') and hour < 12:
            hour += 12
        elif period == '中午' and hour < 11:
            hour += 12
        elif period in ('上午', '早上', '早晨', '凌晨', '今早', '今晨') and hour == 12:
            hour = 0
        if hour <= 23:
            found.append((match, f'{hour:02}:{minute:02}'))
    return found


def parse_natural(text, base_day=None):
    """Parse common Chinese schedule phrases into a new-event payload."""
    raw = ' '.join(str(text or '').split())
    if not raw or len(raw) > 300:
        raise ValueError('请输入 1–300 字的安排。')
    today = date_value(base_day) or date.today()
    target, repeat, repeat_days, priority = today, '', [], 'mid'
    cleaned = raw

    # Recurrence must be recognized before weekday dates (e.g. 每周五).
    rep_match = re.search(r'每周工作日|每(?:个)?工作日|每天|每日|每周(?:([一二三四五六日天]))?|每月|每年', cleaned)
    if rep_match:
        term = rep_match[0]
        repeat = 'weekdays' if '工作日' in term else 'daily' if term in ('每天', '每日') else 'weekly' if term.startswith('每周') else 'monthly' if term == '每月' else 'yearly'
        if repeat == 'weekly':
            repeat_days = [WEEKDAYS[rep_match[1]]] if rep_match[1] else []
            if rep_match[1]:
                tail = cleaned[rep_match.end():]
                rest_days = re.findall(r'(?:周|星期)([一二三四五六日天])', tail)
                repeat_days = sorted(set(repeat_days + [WEEKDAYS[d] for d in rest_days]))
                tail = re.sub(r'(?:周|星期)[一二三四五六日天]', ' ', tail)
                cleaned = cleaned[:rep_match.end()] + tail
                target = _next_weekday(today, repeat_days[0], 'this')
            elif '工作日' in term:
                repeat = 'weekdays'
                repeat_days = []
                target = _next_weekday(today, 0, 'this')
        cleaned = cleaned.replace(term, ' ', 1)

    iso = re.search(r'(?<!\d)(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?', cleaned)
    md = None
    if iso:
        try:
            target = date(int(iso[1]), int(iso[2]), int(iso[3]))
            cleaned = cleaned.replace(iso[0], ' ', 1)
        except ValueError:
            raise ValueError('日期不存在，请检查年月日。') from None
    elif (md := re.search(r'(?<!\d)(\d{1,2})月(\d{1,2})日?', cleaned)):
        try:
            target = date(today.year, int(md[1]), int(md[2]))
            if target < today:
                target = date(today.year + 1, target.month, target.day)
            cleaned = cleaned.replace(md[0], ' ', 1)
        except ValueError:
            raise ValueError('日期不存在，请检查月日。') from None
    else:
        week = re.search(r'(下周|下星期|本周|这周|周|星期)([一二三四五六日天])', cleaned)
        if week:
            target = _next_weekday(today, WEEKDAYS[week[2]], 'next' if week[1].startswith('下') else 'this')
            cleaned = cleaned.replace(week[0], ' ', 1)
        elif re.search(r'下周|下星期', cleaned):
            target = today + timedelta(days=7 - today.weekday())
            cleaned = re.sub(r'下周|下星期', ' ', cleaned, count=1)
        elif '后天' in cleaned:
            target = today + timedelta(days=2); cleaned = cleaned.replace('后天', ' ', 1)
        elif '明天' in cleaned:
            target = today + timedelta(days=1); cleaned = cleaned.replace('明天', ' ', 1)
        elif any(word in cleaned for word in ('今天', '今晚', '今早')):
            target = today; cleaned = cleaned.replace('今天', ' ', 1) if '今天' in cleaned else cleaned

    deadline = bool(re.search(r'之前完成|以前完成|前完成|截止|之前交|前提交', raw))
    if re.search(r'高优先级|优先级高|紧急', cleaned):
        priority = 'high'
    elif re.search(r'低优先级|优先级低|不重要', cleaned):
        priority = 'low'
    cleaned = re.sub(r'高优先级|优先级高|紧急|低优先级|优先级低|中优先级|不重要', ' ', cleaned)

    duration_match = _DURATION_RE.search(cleaned)
    duration = None
    if duration_match:
        if duration_match.group('onlyminutes'):
            duration = _natural_number(duration_match.group('onlyminutes'))
        else:
            amount_text = duration_match.group('amount')
            amount = 0.5 if amount_text == '半' else float(amount_text) if re.fullmatch(r'\d+(?:\.\d+)?', amount_text) else _natural_number(amount_text)
            duration = round(amount * 60) + (_natural_number(duration_match.group('minutes')) or 0)
        cleaned = cleaned[:duration_match.start()] + ' ' + cleaned[duration_match.end():]

    clocks = _clock_values(cleaned)
    if not clocks and _TIME_HINT_RE.search(cleaned):
        raise ValueError('没有识别到有效时刻，请写成“下午3点”或“15:00”。')
    start = clocks[0][1] if clocks else ''
    end = ''
    used = clocks[:1]
    if len(clocks) > 1:
        gap = cleaned[clocks[0][0].end():clocks[1][0].start()]
        if re.search(r'从|到|至|[-–—~～]', gap):
            end = clocks[1][1]
            if not clocks[1][0].group('period') and clocks[0][0].group('period') in ('下午', '傍晚', '晚上'):
                if time_minutes(end) < time_minutes(start):
                    end = f'{time_minutes(end)//60+12:02}:{time_minutes(end)%60:02}'
            used = clocks[:2]
    for match, _value in reversed(used):
        cleaned = cleaned[:match.start()] + ' ' + cleaned[match.end():]
    if not end and duration and start:
        end_min = time_minutes(start) + duration
        if end_min < 1440:
            end = f'{end_min // 60:02}:{end_min % 60:02}'

    cleaned = re.sub(r'从|到|至|[-–—~～](?=\s*\d)', ' ', cleaned)
    cleaned = re.sub(r'明天下午|明天早上|明天晚上|今天下午|今天早上|今天晚上|今晚|今早|上午|早上|早晨|中午|下午|傍晚|晚上|凌晨|左右|持续|用时|耗时|预计|大约|之前完成|以前完成|前完成|截止|之前交|前提交', ' ', cleaned)
    title = re.sub(r'[，,、；;]+', ' ', cleaned)
    title = re.sub(r'\s+', ' ', title).strip(' \t，,。；;:：-')[:60]
    if not title:
        raise ValueError('没有识别到日程标题，请补充事项名称。')
    kind = 'event' if start and end else 'point'
    return {'title': title, 'date': target.isoformat(), 'start': start, 'end': end,
            'kind': kind, 'priority': priority, 'repeat': repeat, 'repeatDays': repeat_days,
            'estimate': duration or (time_minutes(end) - time_minutes(start) if start and end else 0),
            'deadline': target.isoformat() if deadline else ''}


def parse_ics(text):
    """Parse a bounded VEVENT subset; no network or attachment data is read."""
    if not isinstance(text, str) or len(text) > 2_000_000:
        raise ValueError('日历文件为空或超过 2 MB。')
    lines = re.sub(r'\r\n[ \t]', '', text).replace('\r\n', '\n').replace('\r', '\n').split('\n')
    events, current = [], None
    for line in lines:
        if line == 'BEGIN:VEVENT':
            current = {}
        elif line == 'END:VEVENT' and current is not None:
            events.append(current); current = None
        elif current is not None and ':' in line:
            key, value = line.split(':', 1)
            name, _sep, params = key.partition(';')
            current.setdefault(name.upper(), []).append(value)
            if params:
                current.setdefault(name.upper() + '_PARAMS', []).append(params)
    result = []
    for ev in events:
        if ev.get('DURATION') and not ev.get('DTEND'):
            raise ValueError('iCalendar 中使用了暂不支持的 DURATION；请先在日历中转换为结束时间。')
        start_raw = (ev.get('DTSTART') or [''])[0]
        end_raw = (ev.get('DTEND') or [''])[0]
        def parse_dt(raw, params=''):
            if re.fullmatch(r'\d{8}', raw):
                return date.fromisoformat(raw[:4]+'-'+raw[4:6]+'-'+raw[6:8]), ''
            match = re.fullmatch(r'(\d{8})T(\d{4})(\d{2})?(Z?)', raw)
            if not match:
                return None, ''
            stamp = match[1] + 'T' + match[2] + (match[3] or '00')
            value = datetime.strptime(stamp, '%Y%m%dT%H%M%S')
            zone = re.search(r'(?:^|;)TZID=([^;]+)', params, re.I)
            if match[4] == 'Z':
                value = value.replace(tzinfo=timezone.utc).astimezone()
            elif zone:
                zone_name = zone[1]
                if zone_name.upper() in ('UTC', 'ETC/UTC', 'GMT', 'ETC/GMT'):
                    value = value.replace(tzinfo=timezone.utc).astimezone()
                else:
                    try:
                        value = value.replace(tzinfo=ZoneInfo(zone_name)).astimezone()
                    except ZoneInfoNotFoundError as error:
                        if _same_as_windows_local(zone_name):
                            # Windows' datetime.now().astimezone().tzinfo is a
                            # fixed offset; mktime uses the OS timezone rules
                            # for this event date, including daylight saving.
                            value = datetime.fromtimestamp(time.mktime(value.timetuple()))
                        else:
                            raise ValueError('无法识别 iCalendar 时区，请先在日历中转为本地时间。') from error
            return value.date(), value.strftime('%H:%M')
        start_day, start = parse_dt(start_raw, (ev.get('DTSTART_PARAMS') or [''])[0])
        end_day, end = parse_dt(end_raw, (ev.get('DTEND_PARAMS') or [''])[0])
        if not start_day:
            continue
        if bool(start) != bool(end) and end_raw:
            raise ValueError('iCalendar 的开始和结束数据类型不一致，请先在日历中修正。')
        if start and end_day and end_day != start_day:
            raise ValueError('跨午夜的定时事件无法安全转换，请先在日历中拆分后导入。')
        if start and end and time_minutes(end) <= time_minutes(start):
            raise ValueError('iCalendar 事件结束时间必须晚于开始时间。')
        if not start and end_day and end_day > start_day:
            end_day -= timedelta(days=1)  # RFC 5545 date end is exclusive.
        rule = (ev.get('RRULE') or [''])[0].upper()
        rule_parts = rule.split(';') if rule else []
        if any('=' not in part for part in rule_parts):
            raise ValueError('iCalendar 重复规则格式无效，已停止导入。')
        fields = dict(part.split('=', 1) for part in rule_parts)
        if len(fields) != len(rule_parts):
            raise ValueError('iCalendar 重复规则含有重复字段，已停止导入。')
        freq = fields.get('FREQ', '')
        interval = fields.get('INTERVAL', '1')
        count = fields.get('COUNT')
        # The workbench supports unit-frequency recurrences. Do not silently
        # import a biweekly/monthly-by-date rule as a different schedule.
        repeat = {'DAILY':'daily','WEEKLY':'weekly','MONTHLY':'monthly','YEARLY':'yearly'}.get(freq, '') if interval == '1' and not count else ''
        if rule and not freq:
            raise ValueError('iCalendar 重复规则缺少 FREQ，已停止导入。')
        if rule and freq and not repeat:
            raise ValueError('iCalendar 中包含暂不支持的重复规则，已停止导入以免把重复日程误当成单次事项。')
        if rule and set(fields) - {'FREQ', 'INTERVAL', 'BYDAY', 'UNTIL'}:
            raise ValueError('iCalendar 中包含当前无法完整保留的重复规则，已停止导入。')
        if fields.get('BYDAY') and freq != 'WEEKLY':
            raise ValueError('iCalendar 中包含暂不支持的 BYDAY 规则，已停止导入以免丢失重复日期。')
        if fields.get('BYDAY') and any(day not in ICS_WEEKDAYS for day in fields['BYDAY'].split(',')):
            raise ValueError('iCalendar 中包含带序号的 BYDAY 规则，当前无法完整保留。')
        if ev.get('EXDATE') or ev.get('RDATE'):
            raise ValueError('iCalendar 中含有单独增删的重复日期，当前版本无法完整保留，已停止导入。')
        if repeat == 'weekly' and fields.get('BYDAY') == 'MO,TU,WE,TH,FR':
            repeat = 'weekdays'
        title = (ev.get('SUMMARY') or ['日程'])[0].replace('\\n', ' ').replace('\\,', ',').replace('\\;', ';').replace('\\\\', '\\')[:60]
        description = (ev.get('DESCRIPTION') or [''])[0].replace('\\n', ' ').replace('\\,', ',').replace('\\;', ';').replace('\\\\', '\\')[:200]
        item = {'title': title, 'date': start_day.isoformat(), 'start': start, 'end': end,
                'end_date': end_day.isoformat() if end_day and end_day != start_day else '',
                'kind': 'event' if start and end else 'point', 'priority': 'high' if (ev.get('PRIORITY') or [''])[0] == '1' else 'low' if (ev.get('PRIORITY') or [''])[0] == '9' else 'mid',
                'note': description, 'repeat': repeat}
        if repeat == 'weekly' and fields.get('BYDAY'):
            item['repeatDays'] = [ICS_WEEKDAYS[x] for x in fields['BYDAY'].split(',') if x in ICS_WEEKDAYS]
        until = fields.get('UNTIL', '')
        if len(until) >= 8 and until[:8].isdigit():
            item['repeatUntil'] = until[:4]+'-'+until[4:6]+'-'+until[6:8]
        result.append(item)
    return result


def export_ics(items):
    def esc(value):
        return str(value or '').replace('\\', '\\\\').replace('\n', '\\n').replace(',', '\\,').replace(';', '\\;')
    out = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Local Workbench//Schedule//ZH', 'CALSCALE:GREGORIAN']
    for ev in items:
        day = date_value(ev.get('date'))
        if not day:
            continue
        out.extend(['BEGIN:VEVENT', 'UID:' + esc(ev.get('id') or ev.get('title')) + '@local-workbench',
                    'DTSTAMP:' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'), 'SUMMARY:' + esc(ev.get('title'))])
        if ev.get('start'):
            out.append('DTSTART:' + day.strftime('%Y%m%d') + 'T' + ev['start'].replace(':', '') + '00')
            if ev.get('end'):
                out.append('DTEND:' + day.strftime('%Y%m%d') + 'T' + ev['end'].replace(':', '') + '00')
        else:
            out.append('DTSTART;VALUE=DATE:' + day.strftime('%Y%m%d'))
            end_day = date_value(ev.get('end_date'))
            if end_day and end_day >= day:
                out.append('DTEND;VALUE=DATE:' + (end_day + timedelta(days=1)).strftime('%Y%m%d'))
        if ev.get('note'): out.append('DESCRIPTION:' + esc(ev['note']))
        if ev.get('priority') == 'high': out.append('PRIORITY:1')
        elif ev.get('priority') == 'low': out.append('PRIORITY:9')
        if ev.get('repeat') in ('daily', 'weekly', 'monthly', 'yearly', 'weekdays'):
            freq = {'daily':'DAILY','weekly':'WEEKLY','monthly':'MONTHLY','yearly':'YEARLY','weekdays':'WEEKLY'}[ev['repeat']]
            days = ev.get('repeatDays') or []
            suffix = ';BYDAY=' + ','.join(ICS_BYDAY[d] for d in sorted(set(days)) if d in ICS_BYDAY) if days else ';BYDAY=MO,TU,WE,TH,FR' if ev['repeat'] == 'weekdays' else ''
            until = date_value(ev.get('repeatUntil'))
            if until: suffix += ';UNTIL=' + until.strftime('%Y%m%d')
            out.append('RRULE:FREQ=' + freq + suffix)
        out.append('END:VEVENT')
    out.append('END:VCALENDAR')
    return '\r\n'.join(out) + '\r\n'
