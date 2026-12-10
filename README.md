# Splatoon 1 简体中文补丁

[![build](../../actions/workflows/build.yml/badge.svg)](../../actions/workflows/build.yml)

《斯普拉遁》（Splatoon，Wii U 日版）的简体中文汉化补丁源码与构建工具。

本仓库**只包含翻译文本、字体配置、文本排版规则和构建脚本**，不包含游戏原始文件或字体文件。
构建时所需的二进制素材由发布者另行托管，通过 `tools/fetch_assets.py` 下载并按 SHA-256 校验。

> **免责声明**
>
> 本项目与任天堂（Nintendo）无关。补丁仅供已合法持有游戏副本的用户作个人备份与本地化用途。
>
> 请勿分发游戏本体、字体文件或任何由此衍生的完整资源包。翻译文本版权归各贡献者所有。
>

---

## 特性

- **文本层汉化**：直接修改 `CommonMsg_JPja.szs` / `LayoutMsg_JPja.szs` 中的 MSBT 文本，保留原版格式标签、图标与控制字符。
- **字体层重建**：从原版 BFFNT 出发，保留拉丁字母、假名、符号与图片字，逐字渲染中文字形，匹配原版的字号、基线、字宽与描边。
- **自动排版**：按原文行数/行宽比例断行，保护数字、日期、受保护词组，避免 `0.\n0%` 这类切分错误。
- **可复现构建**：素材哈希固定，GitHub Actions 自动构建并产出补丁包。

## 目录结构

```
.
├── assets/manifest.json     # 构建素材清单（路径、大小、SHA-256）
├── version.json             # 版本号、语言标记与显示模板
├── fonts/                   # 字体文件（自行准备）
├── game/content/            # 游戏原始素材（自行准备）
├── patch/                   # 翻译数据、字体配置、排版规则
│   ├── messages/            # Common / Layout 的 MSBT 译文
│   ├── fonts/               # fonts.json、glyph_overrides.json、额外字符集
│   └── text/rules.json      # 受保护词组等规则
├── tools/
│   ├── patch_tool.py        # 主构建入口
│   ├── build_version.py     # 版本通道解析（release/snapshot/modified）
│   ├── fetch_assets.py      # 素材下载与校验
│   ├── szs_tool.py          # Yaz0 / SARC 解包与打包
│   ├── msbt_tool.py         # MSBT 解析与重建
│   ├── bffnt_edit.py        # BFFNT 字体解析、BC4/GX2 编解码、字形重建
│   └── scan_layout_fonts.py # BFLYT 字体/文本扫描（开发工具）
├── Makefile
└── requirements.txt
```

## 环境要求

- Python 3.9+（CI 使用 3.11）
- `numpy`、`Pillow`（见 `requirements.txt`）
- 构建素材：日版游戏的以下文件，以及三个字体文件

```
game/content/Font/BmpFont_JP.szs
game/content/Message/CommonMsg_JPja.szs
game/content/Message/LayoutMsg_JPja.szs
game/content/Pack/Layout.pack

fonts/DFZongyi-SC-Otf-W9.otf
fonts/SourceHanSansSC-Heavy.otf
fonts/BlitzBold.otf
```

> 不需要完整游戏解包，构建只读取上面 4 个游戏文件。

## 快速开始

```bash
git clone <repo-url>
cd splatoon1-sc

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 方式一：从 OSS 下载（推荐）
export ASSETS_BASE_URL="https://your-oss.example.com/splatoon1-assets"
make assets

# 方式二：手动把上述 7 个文件放到对应路径
make check-assets                # 校验大小与 SHA-256

make build                       # 输出到 dist/
make verify                      # 检查产物可正常解包
make package                     # 生成 splatoon1-zh-patch.zip
```

`make build` 的等价命令：

```bash
python tools/patch_tool.py apply \
  --game game/content --patch patch --fonts fonts --out dist
```

产物：

```
dist/content/Message/CommonMsg_JPja.szs
dist/content/Message/LayoutMsg_JPja.szs
dist/content/Font/BmpFont_JP.szs
```

安装时把 `dist/content` 下的文件按原路径覆盖到资源加载器（如 SDCafiine）对应游戏的
`content` 目录即可；具体路径取决于你使用的加载方式与游戏区域版本。

## 版本号与构建通道

标题界面显示的版本串由仓库根目录的 `version.json` 控制，构建时写入
`patch/messages/Layout/Plaza/Plz_Title_00.msbt.json` 的 `{{BUILD_VERSION}}` 占位符，
无需改代码：

```json
{
  "version": "1.0.0",
  "language": "S",
  "hash_prefix": "",
  "hash_length": 6,
  "templates": {
    "release": "{version}-{language}R",
    "snapshot": "{hash}-{language}",
    "modified": "{version}-{language}M",
    "modified_snapshot": "{hash}-{language}M"
  }
}
```

- `version`：补丁版本号；`language`：语言标记（`S` 简体，后续繁体用 `T`）。
- `templates` 支持 `{version}`、`{language}`、`{hash}` 三个占位符，可按需调整后缀。
- 构建通道由 `CHANNEL` 决定：

| 通道 | 场景 | 显示示例 |
|---|---|---|
| `auto`（默认） | 干净的 git 检出 | `1a2b3c-S` |
| `auto` | 工作区有未提交改动 | `1a2b3c-SM` |
| `auto` | 无 git / 无法识别提交 | `1.0.0-SM` |
| `release` | 正式发布 | `1.0.0-SR` |
| `snapshot` | 强制使用提交哈希 | `1a2b3c-S` |

```bash
make build                  # 自动判断
make build CHANNEL=release  # 正式版
python tools/patch_tool.py apply ... --build-label 1.0.0-SR  # 完全手动指定
```

CI 中主线 / PR 构建使用 `auto`（显示提交哈希），推送 `v*` 标签时自动切到
`release`（显示 `version.json` 里的版本号 + `R`）。

标题界面的版本号和版权行已在 `Plz_Title_00.msbt.json` 的 `no_wrap` 列表中标记：
构建器不会自动断行，并把空格换成不换行空格，避免运行时再次折行。其他固定单行文本
也可以用同样的方式标记。

版权行的年份使用 `{{BUILD_YEAR}}`，构建时自动取当前年份，跨年后重新构建即可更新；
需要固定年份时可加 `--build-year 2027`。

## 修改翻译与字体

- 翻译写在 `patch/messages/{Common,Layout}/<相对路径>.json`，key 为 MSBT label，无 label 时用 `#索引`。
- 占位符、换行、标签规则详见 [`patch/README.md`](patch/README.md)。
- 字体平面、字号、基线、描边、动态文本来源配置在 `patch/fonts/fonts.json`；个别字微调写在 `glyph_overrides.json`。
- 新增字符无需手动维护字符集，构建器会从译文和 BFLYT 自动收集。

## 素材托管与 CI

仓库不提交 `fonts/` 与 `game/`。`.github/workflows/build.yml` 在每次 push / PR 时：

1. 安装依赖；
2. 通过 `ASSETS_BASE_URL` 下载素材并校验 SHA-256；
3. 构建、校验并上传 `dist/` 产物（artifact 根目录即 `content/`，解压后可直接使用）；
4. 推送 `v*` 标签时自动把 `content/` 打包为 `splatoon1-zh-patch.zip` 并创建 GitHub Release。

在 **Settings → Secrets and variables → Actions** 中配置其一：

| 名称 | 类型 | 用途 |
|---|---|---|
| `ASSETS_BASE_URL` | Secret | 私有 OSS / 签名网关 |
| `ASSETS_BASE_URL` | Variable | 公开只读的 OSS 地址 |

OSS 上的目录结构需与 `assets/manifest.json` 中的 `path` 一致，例如
`https://.../splatoon1-assets/fonts/BlitzBold.otf`。

新增或替换素材后，请同步更新 `assets/manifest.json` 中的 `path`、`size` 与 `sha256`，
然后本地执行 `python tools/fetch_assets.py --dest . --force` 验证下载链路。

## 贡献

欢迎提交翻译修正、字体调整与构建改进，请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 致谢

感谢以下项目与工具：

- [Switch-Toolbox](https://github.com/KillzXGaming/Switch-Toolbox)
- [Cemu](https://github.com/cemu-project/cemu)
- [hactool](https://github.com/SciresM/hactool)

同时感谢：

- 所有参与翻译、校对与排版测试的贡献者
- Wii U 社区关于 SARC / Yaz0 / MSBT / BFFNT 的公开资料

## 许可

构建工具与脚本以 MIT 协议开源；`patch/` 下的翻译文本版权归各贡献者所有。
游戏素材、字体文件的版权归其原始权利人，不在本仓库许可范围内。
