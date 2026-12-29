# 第三方声明

本文件记录随本工作台源码分发的第三方文件和与书架适配器有关的外部项目。工作台发布包不包含用户数据、访问密码、Olib 可执行文件、Olib 源码或 Olib 私有插件。

## lunar-javascript 1.7.9

文件：`vendor/lunar.js`  
项目：`lunar-javascript`  
版权：Copyright (c) 2018 6tail  
许可证：MIT  
来源：<https://github.com/6tail/lunar-javascript>；许可证原文：<https://cdn.jsdelivr.net/npm/lunar-javascript@1.7.9/LICENSE>

该文件按 MIT 许可证保留。MIT 许可证全文如下：

```text
MIT License

Copyright (c) 2018 6tail

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Olib compatibility adapter

The workbench only makes HTTP requests to a locally installed Olib-compatible application and does not redistribute Olib source code, binaries, or private plugins. It is not an official Olib component and has no affiliation with Olib.

Public repository information identifies the desktop project `shiyi-0x7f/OlibTauri` as GPLv3. The upstream raw LICENSE file could not be fetched during this preparation because the network request timed out, so this note records the public repository classification without claiming to reproduce the upstream license text. This is not legal advice. If GPL-covered Olib code or binaries are ever redistributed, their copyright and license notices, GPLv3 text, modification notices, and corresponding source obligations must be handled under GPLv3; this package does not include those materials.

The separate mobile repository `shiyi-0x7f/olib-mobile` was observed locally with an MIT license containing additional disclaimers. It is a different project; its private `vendor` plugin and source are excluded from this package, and its terms do not determine the desktop OlibTauri license.
