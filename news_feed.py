"""工作台资讯：规则校验、并行读取 RSS/Atom、过滤与去重。这里不写入个人数据。"""
import hashlib
import html
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit


SOURCES = {
    '36kr': ('36氪', 'https://www.36kr.com/feed'),
    'ithome': ('IT之家', 'https://www.ithome.com/rss/'),
    'qbitai': ('量子位', 'https://www.qbitai.com/feed'),
    'oschina': ('开源中国', 'https://www.oschina.net/news/rss'),
    'sspai': ('少数派', 'https://sspai.com/feed'),
    'infoq': ('InfoQ', 'https://www.infoq.cn/feed'),
    'openai': ('OpenAI', 'https://openai.com/news/rss.xml'),
    'github': ('GitHub', 'https://github.blog/feed/'),
    'techcrunch': ('TechCrunch', 'https://techcrunch.com/category/artificial-intelligence/feed/'),
    'hn': ('Hacker News', 'https://hnrss.org/frontpage'),
    'arxiv': ('arXiv cs.AI', 'https://rss.arxiv.org/rss/cs.ai'),
    'githubtrend': ('GitHub 新建高星项目', 'https://api.github.com/search/repositories'),
    'githubtrending': ('GitHub Trending（今日）', 'https://github.com/trending?since=daily'),
    'huggingface': ('Hugging Face Trending', 'https://huggingface.co/api/models?sort=trendingScore&direction=-1&limit=20'),
}
DEFAULTS = {
    'newsBuiltins': ['36kr', 'ithome', 'qbitai', 'oschina', 'sspai', 'infoq'],
    'newsSources': '', 'newsKeywords': 'AI, 人工智能, 大模型, 智能体, 开源, Python',
    'newsExclude': '', 'newsMatch': 'any', 'newsScope': 'both',
    'newsDays': 7, 'newsLimit': 18, 'newsPerSource': 5,
    'newsAutoEnabled': False, 'newsAutoTime': '08:30',
}
CATALOG = [{'id': key, 'name': name, 'default': key in DEFAULTS['newsBuiltins']}
           for key, (name, url) in SOURCES.items()]
CATEGORIES = {
    '大模型': ('大模型', 'llm', 'gpt', 'claude', 'gemini', 'deepseek', 'qwen', 'glm', 'llama'),
    'AI 应用': ('copilot', 'agent', '智能体', '聊天机器人', 'cursor'),
    '开源项目': ('开源', 'open source', 'github', 'hugging face'),
    '投融资': ('融资', '投资', 'ipo', '收购', '估值'),
    '学术研究': ('论文', 'arxiv', 'neurips', 'icml', 'benchmark'),
    '芯片硬件': ('芯片', 'gpu', 'nvidia', '算力', '半导体'),
}


def split_terms(raw):
    if isinstance(raw, list) and all(isinstance(x, str) for x in raw):
        raw = ','.join(raw)
    if not isinstance(raw, str) or len(raw) > 6600:
        raise ValueError('关键词或排除词过长，请精简后再试。')
    # 保留短语里的空格，如 Open Source。
    words = {}
    for token in re.split(r'[,，;；、\r\n]+', raw):
        token = ' '.join(token.split())
        if token:
            words.setdefault(token.casefold(), token)
    if len(words) > 80 or any(len(k) > 80 for k in words):
        raise ValueError('关注词和排除词各最多 80 个，每个最长 80 字。')
    return list(words.values())


def web_url(url):
    if not isinstance(url, str) or not url or len(url) > 2048 or re.search(r'[\s\\]', url):
        return False
    try:
        parsed = urlsplit(url)
        return (parsed.scheme in ('http', 'https') and bool(parsed.hostname)
                and parsed.username is None and parsed.port != 0)
    except ValueError:
        return False


def sources(settings):
    selected = settings['newsBuiltins']
    if not isinstance(selected, list) or any(not isinstance(k, str) or k not in SOURCES for k in selected):
        raise ValueError('内置来源无效，请重新选择。')
    feeds = {url: name for key, (name, url) in SOURCES.items() if key in selected}
    extra = settings['newsSources']
    if not isinstance(extra, str) or len(extra) > 24000:
        raise ValueError('自定义来源格式不正确或过长。')
    for i, line in enumerate(extra.splitlines(), 1):
        if not line.strip():
            continue
        label, sep, address = line.partition('|')
        name = label.strip() if sep else ''
        url = (address if sep else line).strip()
        if len(name) > 40 or not web_url(url):
            raise ValueError(f'自定义源第 {i} 行有误，请填 https://… 或 名称 | https://…')
        feeds.setdefault(url, name or urlsplit(url).hostname.removeprefix('www.'))
    if not feeds:
        raise ValueError('请至少勾选一个来源，或添加自定义 RSS / Atom 地址。')
    if len(feeds) > 20:
        raise ValueError('每次最多启用 20 个来源。')
    return feeds


def normalize(data):
    s = {key: data.get(key, default) for key, default in DEFAULTS.items()}
    for key in ('newsKeywords', 'newsExclude'):
        s[key] = ', '.join(split_terms(s[key]))
    if isinstance(s['newsSources'], list) and all(isinstance(x, str) for x in s['newsSources']):
        s['newsSources'] = '\n'.join(s['newsSources'])
    sources(s)
    s['newsSources'] = '\n'.join(dict.fromkeys(x.strip() for x in s['newsSources'].splitlines() if x.strip()))
    s['newsBuiltins'] = [key for key in SOURCES if key in s['newsBuiltins']]
    if s['newsMatch'] not in ('any', 'all') or s['newsScope'] not in ('title', 'both'):
        raise ValueError('请选择匹配方式和检索范围。')
    if type(s['newsDays']) is not int or s['newsDays'] not in (0, 1, 3, 7, 14, 30):
        raise ValueError('请选择有效的发布时间范围。')
    for key, label, maximum in [('newsLimit', '每次新增', 60), ('newsPerSource', '单源上限', 30)]:
        if type(s[key]) is not int or not 1 <= s[key] <= maximum:
            raise ValueError(f'{label}须为 1 至 {maximum} 的整数。')
    if type(s['newsAutoEnabled']) is not bool or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', str(s['newsAutoTime'])):
        raise ValueError('请设置有效的自动抓取时间（00:00 至 23:59）。')
    return s


def download(url):
    import requests
    start = time.monotonic()
    headers = {'User-Agent': 'LocalWorkbench/1.0 (personal research reader)',
               'Accept': 'application/rss+xml, application/atom+xml, application/xml, text/xml, application/json, */*'}
    if urlsplit(url).hostname == 'api.github.com':
        headers['Accept'] = 'application/vnd.github+json'
        headers['X-GitHub-Api-Version'] = '2022-11-28'
    try:
        with requests.get(url, stream=True, timeout=(4, 8), headers=headers) as response:
            if not response.ok:
                raise ValueError(f'HTTP {response.status_code}')
            body = bytearray()
            for chunk in response.iter_content(32768):
                if time.monotonic() - start > 18:
                    raise ValueError('读取超时')
                body.extend(chunk)
                if len(body) > 4 * 1024 * 1024:
                    raise ValueError('订阅内容超过 4 MB')
            return bytes(body), response.url
    except requests.exceptions.SSLError:
        raise ValueError('证书校验失败') from None
    except requests.Timeout:
        raise ValueError('连接或读取超时') from None
    except requests.RequestException:
        raise ValueError('连接失败，请检查网络或地址') from None


def plain(text):
    text = re.sub(r'<(script|style)\b[^>]*>.*?</\1>', '', text, flags=re.S | re.I)
    return ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', text)).split())


class _GitHubTrending(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.row = None
        self.capture = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get('class') or '').split())
        if tag == 'article' and 'Box-row' in classes:
            self._finish()
            self.row = {'title': '', 'url': '', 'summary': '', 'stars': '', 'daily': ''}
        if self.row is None:
            return
        if self.capture:
            self.capture['nested'] += 1
            return
        href = attrs.get('href', '')
        if (tag == 'a' and not self.row['title']
                and re.fullmatch(r'/[^/]+/[^/?#]+/?', href)):
            self.capture = {'tag': 'a', 'field': 'title', 'parts': [], 'nested': 0}
            self.row['url'] = href
        elif tag == 'p' and 'color-fg-muted' in classes and not self.row['summary']:
            self.capture = {'tag': 'p', 'field': 'summary', 'parts': [], 'nested': 0}
        elif tag == 'a' and href.endswith('/stargazers'):
            self.capture = {'tag': 'a', 'field': 'stars', 'parts': [], 'nested': 0}
        elif tag == 'span' and 'float-sm-right' in classes:
            self.capture = {'tag': 'span', 'field': 'daily', 'parts': [], 'nested': 0}

    def handle_data(self, data):
        if self.capture:
            self.capture['parts'].append(data)

    def handle_endtag(self, tag):
        if not self.capture:
            if tag == 'article' and self.row is not None:
                self._finish()
            return
        if tag == self.capture['tag'] and self.capture['nested'] == 0:
            self.row[self.capture['field']] = plain(' '.join(self.capture['parts']))
            self.capture = None
        else:
            self.capture['nested'] = max(0, self.capture['nested'] - 1)

    def _finish(self):
        if self.row and self.row['url'] and self.row['title']:
            self.row['title'] = self.row['title'].replace(' / ', '/').strip()
            self.rows.append(self.row)
        self.row = None
        self.capture = None


def published(text):
    text = ' '.join(text.split())
    if not text:
        return ''
    for parse, value in ((datetime.fromisoformat, text.replace('Z', '+00:00')),
                         (parsedate_to_datetime, text)):
        try:
            return parse(value).astimezone().strftime('%Y-%m-%d %H:%M')
        except (ValueError, TypeError, OverflowError, OSError):
            continue
    return ''


def entries(xml, base_url):
    parsed_url = urlsplit(base_url)
    if parsed_url.hostname == 'github.com' and parsed_url.path == '/trending':
        parser = _GitHubTrending()
        try:
            parser.feed(xml.decode('utf-8', 'replace'))
            parser.close()
            parser._finish()
        except Exception:
            raise ValueError('GitHub Trending 页面结构无法识别') from None
        if not parser.rows:
            raise ValueError('GitHub Trending 页面没有可读取的项目')
        observed = datetime.now().astimezone().isoformat(timespec='minutes')
        for row in parser.rows[:50]:
            extra = []
            if row['stars']:
                extra.append('总星标 ' + row['stars'])
            if row['daily']:
                extra.append(row['daily'])
            description = ' · '.join(x for x in (row['summary'], *extra) if x)
            yield row['title'][:400], description[:4000], urljoin('https://github.com', row['url']), published(observed)
        return
    if xml.lstrip().startswith((b'{', b'[')):
        try:
            value = __import__('json').loads(xml)
        except (ValueError, UnicodeDecodeError):
            raise ValueError('来源返回的 JSON 无效') from None
        rows = value.get('items', []) if isinstance(value, dict) else value
        if not isinstance(rows, list):
            raise ValueError('来源返回的数据结构不支持')
        for row in rows[:50]:
            if not isinstance(row, dict):
                continue
            if 'full_name' in row:  # GitHub repository search
                title = str(row.get('full_name') or '')
                summary = (str(row.get('description') or '') + f" · ★ {int(row.get('stargazers_count') or 0):,}").strip(' ·')
                url = row.get('html_url') or ''
                stamp = row.get('created_at') or row.get('pushed_at') or ''
            else:  # Hugging Face Hub model listing
                title = str(row.get('id') or '')
                updated = str(row.get('lastModified') or '')[:10]
                summary = (str(row.get('pipeline_tag') or '模型')
                           + f" · 下载 {int(row.get('downloads') or 0):,} · 喜欢 {int(row.get('likes') or 0):,}"
                           + (f" · 最近更新 {updated}" if updated else ''))
                url = 'https://huggingface.co/' + title
                # Hub 排序给的是当前 trendingScore 快照，不是最近修改时间；用抓取时间
                # 表示这次排行榜观察到它，避免把仍在榜上的旧模型误判为时间窗之外。
                stamp = datetime.now().astimezone().isoformat(timespec='minutes')
            yield plain(title)[:400], plain(summary)[:4000], url if web_url(url) else '', published(str(stamp))
        return
    if re.search(br'<(?:!doctype\s+html|html\b)', xml[:1024], re.I):
        raise ValueError('返回的是网页，请检查订阅地址')
    try:
        root = ET.fromstring(xml.lstrip())
    except (ET.ParseError, LookupError, ValueError):
        raise ValueError('订阅内容不是有效的 XML') from None
    # 按本地标签名读取，兼容 Atom、RSS 1/2、dc:date 和 content:encoded。
    def tag(node):
        return node.tag.rsplit('}', 1)[-1].lower()

    if tag(root) not in ('feed', 'rss', 'rdf', 'channel'):
        raise ValueError('不支持的订阅格式，请使用 RSS / Atom')
    for node in root.iter():
        if tag(node) not in ('item', 'entry'):
            continue
        fields, link = {}, ''
        for elem in node:
            key = tag(elem)
            text = ' '.join(elem.itertext()).strip()
            if key == 'link' and elem.get('rel', 'alternate') == 'alternate':
                link = link or (elem.get('href') or text).strip()
            if text:
                fields.setdefault(key, text)
        title = plain(fields.get('title', ''))[:400]
        if not title:
            continue
        try:
            url = urljoin(base_url, link) if link else fields.get('guid') or fields.get('id', '')
        except ValueError:
            url = ''
        summary = next((fields[k] for k in ('summary', 'description', 'encoded', 'content') if k in fields), '')
        stamp = ''
        for key in ('pubdate', 'published', 'date', 'updated'):
            if key in fields:
                stamp = published(fields[key])
                if stamp:
                    break
        yield title, plain(summary)[:4000], url if web_url(url) else '', stamp


def title_key(title):
    # 与历史文章的 ID 一致，避免重新入库。
    return hashlib.md5(re.sub(r'\s+', '', title.lower()).encode()).hexdigest()[:10]


def link_key(url):
    if not url or not web_url(url):
        return ''
    p = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith('utm_') and k.lower() not in ('fbclid', 'gclid', 'spm')]
    return urlunsplit(('', p.netloc.lower(), p.path.rstrip('/'), urlencode(sorted(query)), ''))


def contains(text, term):
    if term == 'ai':
        # AI 也应匹配 OpenAI、AIGC，但不应命中英文里的 mail、said 等。
        return bool(re.search(r'(?<![a-z])(?:open)?ai(?:gc)?(?![a-z])', text))
    return term in text


def fetch(settings):
    now = datetime.now()
    today = now.date()
    # Feed dates are rounded to minutes; allow a brief fetch-time rollover.
    cutoff = (now + timedelta(minutes=2)).strftime('%Y-%m-%d %H:%M')
    include = split_terms(settings['newsKeywords'])
    exclude = [k.casefold() for k in split_terms(settings['newsExclude'])]
    days = settings['newsDays']

    def read_feed(source):
        address, name = source
        info = dict(name=name, scanned=0, matched=0, selected=0, undated=0, future=0)
        items = []
        try:
            request_url = address
            if address == SOURCES['githubtrend'][1]:
                start = (today - __import__('datetime').timedelta(days=1)).isoformat()
                query = urlencode({'q': f'created:>{start} stars:>20', 'sort': 'stars', 'order': 'desc', 'per_page': 30})
                request_url += '?' + query
            for title, summary, url, stamp in entries(*download(request_url)):
                info['scanned'] += 1
                if stamp and stamp > cutoff:
                    info['future'] += 1
                    continue
                if days:
                    if not stamp:
                        info['undated'] += 1
                        continue
                    if not 0 <= (today - date.fromisoformat(stamp[:10])).days < days:
                        continue
                text = (title if settings['newsScope'] == 'title' else title + ' ' + summary).casefold()
                if any(contains(text, k) for k in exclude):
                    continue
                hits = [k for k in include if contains(text, k.casefold())]
                if include and (not hits or (settings['newsMatch'] == 'all' and len(hits) != len(include))):
                    continue
                category = next((c for c, words in CATEGORIES.items() if any(k in text for k in words)), '资讯')
                items.append(dict(id=title_key(title), title=title, summary=summary[:240], source=name,
                                  url=url, published=stamp, date=today.isoformat(), status='inbox',
                                  category=category, hits=hits[:8]))
            info['matched'] = len(items)
            items.sort(key=lambda n: n['published'], reverse=True)
        except ValueError as error:
            info['error'] = str(error)
            items.clear()
        except ImportError:
            info['error'] = '请安装 Python requests 依赖'
        except Exception as error:
            info['error'] = '源读取异常：' + type(error).__name__
            items.clear()
        return info, items

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(read_feed, sources(settings).items()))


def select(batches, existing, settings):
    """先扣除历史和跨源重复，再轮流从各源选取新增，避免单个大源占满列表。"""
    ids = {n.get('id') for n in existing}
    ids.update(title_key(n['title']) for n in existing if n.get('title'))
    links = {link_key(n.get('url')) for n in existing}
    groups, seen_examples, fresh = [], [], []
    for info, items in batches:
        groups.append((dict(info, selected=0), iter(items)))
    while len(fresh) < settings['newsLimit']:
        options = []
        for info, items in groups:
            if info['selected'] >= settings['newsPerSource']:
                continue
            for item in items:
                link = link_key(item['url'])
                if item['id'] in ids or (link and link in links):
                    if len(seen_examples) < 6 and item not in fresh:
                        seen_examples.append(item)
                    continue
                ids.add(item['id'])
                if link:
                    links.add(link)
                options.append((info, item))
                break
        if not options:
            break
        options.sort(key=lambda pair: pair[1]['published'], reverse=True)
        for info, item in options[:settings['newsLimit'] - len(fresh)]:
            info['selected'] += 1
            fresh.append(item)
    fresh.sort(key=lambda n: n['published'], reverse=True)
    rows = [info for info, _ in groups]
    report = dict(at=datetime.now().strftime('%Y-%m-%d %H:%M'), sources=rows,
                  success=sum('error' not in row for row in rows), count=len(fresh),
                  scanned=sum(row['scanned'] for row in rows), matched=sum(row['matched'] for row in rows))
    return fresh, report, fresh[:6] or seen_examples
