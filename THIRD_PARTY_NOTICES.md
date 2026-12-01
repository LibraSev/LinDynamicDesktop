# 第三方组件与素材声明

本项目自身代码以 [MIT](LICENSE) 授权。以下第三方作品各有自己的授权，
随本项目一起分发时必须保留其声明。

---

## SunCalc（BSD-2-Clause）

`src/solar.rs` 是 SunCalc 天文公式的 Rust 移植（日出/日落/晨昏/黄金时刻的角度计算）。
SunCalc 由 Volodymyr Agafonkin 编写，采用 BSD 2-Clause 许可证。
按该许可证要求，源码分发时保留以下完整声明：

```
Copyright (c) 2026, Volodymyr Agafonkin
All rights reserved.

Redistribution and use in source and binary forms, with or without modification, are
permitted provided that the following conditions are met:

   1. Redistributions of source code must retain the above copyright notice, this list of
      conditions and the following disclaimer.

   2. Redistributions in binary form must reproduce the above copyright notice, this list
      of conditions and the following disclaimer in the documentation and/or other materials
      provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY
EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE
COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL,
EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR
TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

- 上游：https://github.com/mourner/suncalc

---

## WinDynamicDesktop（MPL-2.0）

本项目**不是** WinDynamicDesktop 的衍生作品，也没有复制其源代码：

- 主题格式（`.ddw` = zip + 含 `imageFilename` / `dayImageList` / `nightImageList`
  等字段的 JSON）是一种**数据格式**，为实现互操作而遵循，不涉及代码复制
- `src/` 下的 Rust 代码与 `gui/` 下的 Python 代码均为独立实现

WinDynamicDesktop 采用 Mozilla Public License 2.0。**如果你打算把它的 C# 源码
（哪怕是片段）移植进本项目，被移植的那些文件必须继续以 MPL-2.0 发布**，
并在此文件中补充说明。仅"参考其行为/格式"不受此约束。

- 上游：https://github.com/t1m0thyj/WinDynamicDesktop
- 许可证：https://www.mozilla.org/en-US/MPL/2.0/

---

## 主题包素材（不随本项目分发）

仓库内**不包含任何壁纸图片或 `.ddw` 主题包**。README 与测试脚本里出现的主题
是开发者本机文件，每张壁纸的版权属于其原作者：

| 主题 | 素材来源 |
|---|---|
| Mojave / Catalina / Big Sur | Apple Inc. 的 macOS 动态桌面壁纸 |
| Zelda: Wind Waker - Outset Island | Art/.heic by Matt Vince（[mattvince.com](https://www.mattvince.com/product/zelda-windwaker-dynamic-wallpaper-mac-osx)），.ddw 打包 by [@switch64](https://github.com/switch64) |

请自行获取你所在地区合法的主题包。主题文件中的 `imageCredits` 字段会原样显示在界面上。

---

## 运行时依赖

以下依赖由你的发行版或包管理器提供，各自遵循其授权，本项目不重新分发：

- **KDE Plasma / KScreenLocker / Plasma Login Manager** — GPL/LGPL
- **Qt 6 / PyQt6** — LGPL-3.0 / GPL-3.0（PyQt6 为 GPL-3.0 与商业双授权）
- **Rust crates**：`anyhow`(MIT/Apache-2.0)、`chrono`(MIT/Apache-2.0)、
  `clap`(MIT/Apache-2.0)、`serde`/`serde_json`(MIT/Apache-2.0)、
  `toml`(MIT/Apache-2.0)、`zip`(MIT)、`libc`(MIT/Apache-2.0)

---

## 国际化词表

`locales/*.json` 为本项目原创的界面文案，随本项目以 MIT 分发，不包含第三方译文。

实现上没有引入 gettext / Qt Linguist / ICU 等第三方国际化组件，也没有打包 Qt 自带的
`.qm` 翻译文件：词表由 Rust 侧（`src/i18n.rs`）与 Python 侧（`gui/i18n.py`）各自以
JSON 读取，因此无需在此追加额外声明。
