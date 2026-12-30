# local-workbench

一个本机运行的中文网页工作台，把日程、资讯、项目、开发工具、Token 用量和书架入口放在同一页面。服务默认只监听 `127.0.0.1`，数据保存在本地目录，不需要云账号或外部数据库。

## 功能概览

- **日程与待办**：日、周、月、年和议程视图；拖动调整安排；周/日时间块右侧的小拉条可改持续时间；点击事项可编辑标题、日期、时间、重要程度、备注、预计分钟、重复规则和所属项目。支持中文自然语言添加、冲突提示、排期预览以及 ICS 导入/导出。
- **资讯订阅**：内置常用科技资讯源，也可添加 RSS/Atom；支持关注词、排除词、标题/摘要匹配、时间范围、单源上限、试抓预览、主题订阅、每日精选和已读管理。
- **本地项目总结**：每个项目可保存简介、工作目录、截止日期、参考链接和关联资讯。摘要会统计关联日程进度、下一步任务和可用资讯；重复日程按当天完成状态计数。
- **工具与效率**：全局搜索、快速收集、快捷链接、专注计时、独立倒计时、每日简报、浏览器提醒、深色模式和备份恢复。开发工具箱包括 JSON、Base64、URL、命名风格、时间戳和正则小工具，另有可保存/搜索/复制的代码片段库。
- **Token 用量**：今天/本周/本月汇总，可按来源和模型查看输入、输出、缓存读写与费用估算。Command Code 和 OpenCode 为自动只读来源；Claude、Codex 和其他来源可通过表单记录或 JSON 导入。
- **书架**：可选连接本机已登录的 Olib 兼容应用，搜索和下载由工作台后端代办；也可扫描配置的本地书架目录。

## 页面演示

下面的截图来自独立临时实例，内容均为虚构的演示项目、日程和 Token 记录，不包含实际工作台数据。

### 总览

![总览页：日程、项目进度和 Token 快览](docs/screenshots/overview.png)

### 日程安排与编辑

周/日时间块右侧的小拉条可以拖动调整结束时间；点击事项会打开完整编辑表单。

![日程页：时间块和右侧时长拉条](docs/screenshots/schedule.png)

![日程编辑：重要程度、备注、时间和所属项目](docs/screenshots/schedule-edit.png)

### 本地项目总结

![项目摘要：完成进度、下一步任务和关联信息](docs/screenshots/projects.png)

### Token 来源与记录

![Token 页：来源筛选、用量汇总和手动记录](docs/screenshots/tokens.png)

### 工具与维护

<details>
<summary>展开查看工具页截图</summary>

![工具页：快速收集、专注计时、开发者工具、代码片段和倒计时](docs/screenshots/tools.png)

</details>

## 环境要求

- Python 3.10 或更高版本。
- Windows 可双击 `启动工作台.cmd`；该脚本从 PATH 查找 `python.exe` 和 `pythonw.exe`。
- 其他系统可在终端运行 `python3 serve.py --port 8766`。
- 核心服务使用 Python 标准库。日历页面使用仓库内随附的 `vendor/lunar.js`。

## 快速启动

### Windows

1. 安装 Python 3.10+，安装时启用“Add Python to PATH”。
2. 将 `settings.example.json` 复制为 `settings.json`，按需改资讯订阅设置。
3. 双击 `启动工作台.cmd`。
4. 打开 `http://127.0.0.1:8766/`。

如果 Python 不在 PATH，可先设置环境变量，再双击启动脚本：

```powershell
$env:WORKBENCH_PYTHON = 'C:\Path\To\python.exe'
$env:WORKBENCH_PYTHONW = 'C:\Path\To\pythonw.exe'
```

也可以直接启动服务：

```powershell
python serve.py --port 8766
```

### Linux / macOS

```bash
cp settings.example.json settings.json
python3 serve.py --port 8766
```

然后在本机浏览器打开 `http://127.0.0.1:8766/`。停止前台服务按 `Ctrl+C`。

## 初次使用

1. 在页面左侧的“访问密码”区域设置密码。设置后，日程、Token、项目和其他数据 API 会要求登录。
2. 在“日程”创建一条事项，或试用自然语言添加，例如：`明天下午 3 点开会，持续 1 小时`。
3. 在“项目”创建项目并关联日程；项目摘要会根据关联事项计算进度和下一步任务。
4. 在“Token”查看自动来源，或添加 Claude/Codex 的手动记录、导入记录。
5. 在“工具与维护”创建备份；恢复前先确认备份日期，恢复会覆盖同名数据文件。

## Token 来源与接入

| 来源 | 当前方式 | 说明 |
| --- | --- | --- |
| Command Code | 自动只读 | 从本机可用的聚合记录读取，不在手动账本中重复写入 |
| OpenCode | 自动只读 | 兼容新版 `session_message` 和旧版 `message` 表，只提取模型、Token、缓存和费用字段，不读取提示词 |
| Claude | 手动 / JSON 导入 | 当前没有内置自动账单 reader |
| Codex | 手动 / JSON 导入 | 当前没有内置自动账单 reader |
| 其他 | 手动 / JSON 导入 | 可用于预留的其他供应商或本地工具 |

手动记录和导入数据写入 `数据/ledger.json`。导入时建议提供 `externalId`：同一来源下相同 `externalId` 会更新已有记录，避免重复导入。自动来源不能通过手动写入接口伪造或覆盖。

主要接口均要求先登录：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/api/token/sources` | 来源目录和自动/手动模式 |
| `POST` | `/api/token/records/save` | 新增或编辑单条手动记录 |
| `POST` | `/api/token/records/delete` | 删除手动/导入记录 |
| `POST` | `/api/token/records/import` | 批量导入 JSON 记录 |

记录至少要包含日期、`sourceId`、模型、输入或输出 Token 之一。接口字段和校验规则以工作台页面及 `serve.py` 为准。

### OpenCode 数据库配置

默认会检查当前用户目录下的 OpenCode 数据库。需要指定原生数据库时设置：

```text
OPENCODE_DB=/path/to/opencode.db
```

Windows 需要从 WSL 读取时，可以选择设置：

```text
OPENCODE_WSL_DISTRO=Ubuntu
OPENCODE_WSL_DB_PATH=~/.local/share/opencode/opencode.db
```

WSL reader 通过只读连接查询聚合字段，不会读取消息正文或把数据写回 OpenCode 数据库。没有可靠 reader 的来源应使用手动记录或 JSON 导入，不要把估算值当作供应商账单。

## 数据、配置与备份

- `settings.json` 保存资讯规则；仓库只提供不含个人订阅内容的 `settings.example.json`。
- 首次运行会创建 `数据/`，主要保存 `schedule.json`、`news.json`、`ledger.json`、`tokens.json`、`vault.json`、`workbench.json` 和 `auth.json`。
- 登录密码以加盐哈希存放在 `数据/auth.json`。工作台创建的日常备份不包含 `auth.json`，因此迁移到新目录后需要重新设置访问密码。
- 备份包含日程、资讯、Token、项目和工作台偏好等数据。恢复会覆盖备份中同名文件，重要数据应另存一份。
- `数据/`、`settings.json`、数据库、导出文件和本地备份都属于运行时或个人内容，不要提交到公开仓库。

以下环境变量可选：

| 变量 | 用途 |
| --- | --- |
| `WORKBENCH_PYTHON` | Windows 启动脚本使用的 Python 路径 |
| `WORKBENCH_PYTHONW` | Windows 后台服务使用的 Pythonw 路径 |
| `WORKBENCH_BOOKS_DIR` | 本地书架目录；默认是工作台目录下的 `books/` |
| `OPENCODE_DB` | OpenCode 原生数据库路径 |
| `OPENCODE_WSL_DISTRO` | Windows 下指定 WSL 发行版 |
| `OPENCODE_WSL_DB_PATH` | WSL 内 OpenCode 数据库路径 |

## 书架与 Olib

书架适配器与本机安装并已登录的 Olib 兼容应用交互；它不包含 Olib 源码、二进制或私有插件，也不是 Olib 官方组件。若未安装或登录 Olib，搜索/下载功能会提示无法读取本机登录状态；其他工作台功能仍可使用。

为限制下载风险，返回的下载链接必须是 HTTPS，主机必须属于内置 Olib 镜像域名或其子域，单个文件限制为 512 MB。请自行确认第三方服务条款、账号规则和下载内容的版权责任。

公开仓库信息显示，桌面 Olib 3.6.2 对应项目 `shiyi-0x7f/OlibTauri` 使用 GPLv3；本工作台只进行独立的 HTTP 兼容调用，没有复制或分发它的代码或二进制。若以后分发 OlibTauri 的 GPL 覆盖代码/二进制，需要保留版权、许可证和无担保声明，附许可证文本，标注修改，并按 GPLv3 提供对应源码和整体许可。该判断基于公开仓库信息，不是法律意见。移动端 `shiyi-0x7f/olib-mobile` 是另一个项目，其带附加免责声明的 MIT 条款不代表桌面端 OlibTauri 的许可证。更多说明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

## 安全说明

- 服务绑定 `127.0.0.1`，适用于本机使用；不要把它直接暴露到公网或不受信任的局域网。
- 访问密码是本机工作台的额外门禁，不替代操作系统账户保护和磁盘加密。
- 不要公开分享 `数据/`、`settings.json`、数据库、浏览器状态或备份包。
- 书架下载只允许白名单 HTTPS 主机，并限制单文件大小；这不代表下载内容本身安全或合法。

## 故障排查

- **端口 8766 已占用**：先确认是否已有工作台在运行；同一端口不要重复启动第二个实例。需要并行测试时使用另一个端口。
- **Windows 找不到 Python**：检查 PATH，或设置 `WORKBENCH_PYTHON` / `WORKBENCH_PYTHONW`。
- **OpenCode 显示暂无记录**：确认数据库路径和 WSL 发行版设置；reader 只显示数据库中实际存在且有 Token 字段的记录。
- **Olib 搜索不可用**：确认本机 Olib 已安装并登录；工作台不会保存或要求手工输入 Olib 凭据。
- **页面无法连接**：确认服务进程仍运行，再点页面里的连接检查；如果刚更换文件，刷新浏览器页面。

## 许可

本项目按 MIT License 发布，详见 [`LICENSE`](LICENSE)。随附第三方文件的版权及许可证记录见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。
