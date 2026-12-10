# Splatoon 1 简体中文 Patch 工程

这个目录只包含**翻译数据、字体配置、文本规则**。

## 目录

```
patch/
  messages/
    Common/<相对路径>.json       # {label 或 #index: 译文}
    Layout/<相对路径>.json
  fonts/
    fonts.json                  # 字体平面、字号、基线、描边、字体文件名
    glyph_overrides.json        # 人工微调：{plane: {char: {dx,dy,skip}}}
    charset_extra/<plane>.txt   # 可选，额外字符
  text/
    rules.json                  # 受保护词组、列表符号
```

## 修改翻译

以 `messages/Common/Weapon/WeaponName_Main.msbt.json` 为例：

```json
{
  "schema": 2,
  "file": "Weapon/WeaponName_Main.msbt",
  "translations": {
    "Shot_First_00": "新叶射击枪"
  }
}
```

- key 优先用 MSBT 的 label；没有 label 时用 `#索引`。
- 顶层可选 `"no_wrap": ["标签", ...]`：标记的条目**不做任何自动断行**，
  构建器会把可断行的空格（半角/全角）替换为不换行空格 U+00A0，
  只保留译文里显式写的 `\n` 作为换行点。适合标题界面的版本号、版权行等
  固定单行文本：

```json
{
  "schema": 2,
  "file": "Plaza/Plz_Title_00.msbt",
  "no_wrap": ["T_Nintendo_00", "T_Version_00"],
  "translations": {
    "T_Version_00": "Ver.{{TAG:3.0.0}}\nChinese Ver.{{BUILD_VERSION}}"
  }
}
```
- 占位符格式（schema 2）：
  - `{{TAG:g.i.n}}`：0x0E 格式/控制标签；`g`=group，`i`=index，`n`=同 key 出现序号。
  - `{{/TAG:g.i.n}}`：显式结束标签（0x0F，或 0x0E 且参数以 0xFFFF 结尾）。
  - `{{ICON:E1A3.n}}`：GambitPic 图标字符（PUA）。
  - `{{CTRL:000A.n}}`：其他控制字符。
  - `{{BUILD_VERSION}}`：构建时写入的补丁版本号（来自仓库根目录 `version.json`，
    按 release / snapshot / modified 通道解析），不是游戏标签，构建前会被替换。
  - `{{BUILD_YEAR}}`：构建时的年份（如 `2026`），用于版权行自动跨年；
    可用 `--build-year` 覆盖。
  - 换行直接写 `\n`。**UI 文本里写了 `\n` 就按原样保留，构建器不会再移动或删除。**
  - UI 文本没写 `\n` 时，构建器按原文行数/行宽比例自动断行，保证行数 1:1。
  - 对话（Talk/Narration）保持连续，不要在句中自行断行。
- 所有非换行的 TAG/ICON/CTRL 必须各出现一次；TAG 顺序可随语序调整，结束时不要漏掉 `{{/TAG...}}`。
- 同一 key 改完直接重新构建即可。

## 修改字体

`fonts.json` 每个平面：

```json
"GambitMain": {
  "font": "art_main", "fallback": "art_fallback", "latin_font": "latin",
  "size": 44, "stroke": 2,
  "baseline": 50, "latin_size": 48, "latin_baseline": 54, "latin_stroke": 2,
  "x0": 0, "gw": 44, "cw": 41, "keep_all_non_kanji": true
}
```

- `font/fallback/latin_font` 是 `fonts` 字段里的别名，实际路径由命令行 `--fonts` 目录拼接。
- `size`/`stroke`/`baseline` 是某个平面所有汉字共用的值；**不要逐字改字号或基线**。
- `latin_size`/`latin_baseline`/`latin_stroke` 用于补入的英文/假名。
- 新补的英文/符号会按该平面的描边规范渲染（Main 2px、Msg 2px、L 6px，50% 白）。
- GambitL 设置 `replace_latin: true`：原版英文字母全部丢弃，统一用 BlitzBold 重补，保证 L 平面英文基线一致。
- `message_sources`：声明“BFLYT 运行时用该字体显示、但字符串存放在 MSBT”的动态文本来源（如模式名、地图名、规则名）。构建器会从**已翻译的输出 MSBT** 收集这些字符，不再只依赖 BFLYT 里的占位文字。路径相对 `messages/`，例如：
  ```json
  "message_sources": [
    "Common/VSGame/VSGameModeName.msbt",
    "Common/VSGame/VSStageName.msbt",
    "Common/VSGame/VSRuleName.msbt"
  ]
  ```
  以后新增 GambitL 动态文本时，把对应 MSBT 加到这里即可。
- `glyph_overrides.json` 只用于个别字的人工微调，例如：

```json
{"planes":{"GambitMain":{"中":{"dx":0,"dy":-1}}}}
```

`{"skip": true}` 可让某个字不进入字体。


## 构建

构建只需要以下素材，不需要完整游戏解包：

```
workspace
|
+---fonts
|       BlitzBold.otf
|       DFZongyi-SC-Otf-W9.otf
|       SourceHanSansSC-Heavy.otf
|
\---game
    \---content
        +---Font
        |       BmpFont_JP.szs
        +---Message
        |       CommonMsg_JPja.szs
        |       LayoutMsg_JPja.szs
        \---Pack
                Layout.pack
```

素材不在仓库中，可通过 `ASSETS_BASE_URL` 自动下载并校验：

```bash
make assets        # python tools/fetch_assets.py --dest .
```

在仓库根目录：

```bash
make build
```

产物在 `dist/content/`：

```
dist/content/Message/CommonMsg_JPja.szs
dist/content/Message/LayoutMsg_JPja.szs
dist/content/Font/BmpFont_JP.szs
```
