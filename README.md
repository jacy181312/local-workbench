# local-workbench

本地网页工作台

这是一个独立运行的本地网页工作台，包含日程、资讯、项目、工具、Token 用量和书架入口。它使用 Python 标准库提供本机 HTTP 服务，数据默认保存在工作台目录下的 `数据/`，首次启动时自动创建。

## 运行

1. 安装 Python 3.10 或更高版本。
2. 复制 `settings.example.json` 为 `settings.json`，按需调整资讯来源和抓取规则。
3. 运行 `python serve.py --port 8766`，或在 Windows 双击 `启动工作台.cmd`。
4. 打开 `http://127.0.0.1:8766/`。

Windows 启动脚本默认使用 PATH 中的 `python.exe`/`pythonw.exe`。如果 Python 不在 PATH，可设置 `WORKBENCH_PYTHON` 和可选的 `WORKBENCH_PYTHONW` 环境变量。OpenCode reader 默认检查当前用户目录；需要指定原生数据库时可设置 `OPENCODE_DB`。Windows 还可用 `OPENCODE_WSL_DISTRO` 指定 WSL 发行版、用 `OPENCODE_WSL_DB_PATH` 指定其中的数据库路径；默认路径为 WSL 用户目录下 `.local/share/opencode/opencode.db`。

## 数据与安全

- `数据/`、`settings.json`、访问密码和本地数据库属于运行时内容，不应提交到公开仓库。
- 工作台只绑定 `127.0.0.1`。启用访问密码后，数据 API 需要登录。
- OpenCode 用量适配器只读本机数据库中的聚合 Token 字段，不读取或展示提示词，也不写入手动账本。
- Claude、Codex 和其他来源目前通过统一接口手动记录或 JSON 导入，不能在没有可靠数据源时自动生成用量。
- `WORKBENCH_BOOKS_DIR` 可指定本地书架目录；未设置时使用工作台目录下的 `books/`。书架适配器不包含 Olib 源码、二进制或私有插件。

## Olib 兼容适配器说明

书架功能通过本机已登录的 Olib 兼容 HTTP 接口工作。本项目不是 Olib 官方组件，也不包含 Olib 的源码、二进制或私有插件；使用者应自行确认第三方服务条款、账号使用规则和下载内容的版权责任。

公开仓库信息显示桌面 Olib 3.6.2 对应的 `shiyi-0x7f/OlibTauri` 使用 GPLv3。当前工作台只做独立 HTTP 兼容调用，没有复制或分发该项目的代码和二进制，因此发布包不把它当作本项目依赖。若将来分发 OlibTauri 的 GPL 覆盖代码或二进制，必须按 GPLv3 保留版权、许可证和无担保声明，附上许可证文本，标明修改，按 GPLv3 提供整体，并避免附加冲突限制。该判断基于公开仓库信息，不是法律意见。

本机另有一个不同的移动端仓库 `shiyi-0x7f/olib-mobile`，其公开说明采用带附加免责声明的 MIT 条款；它的私有 vendor 插件不随本工作台发布，也不能用移动端条款替代桌面端项目的许可证判断。

第三方依赖和许可证记录见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。
