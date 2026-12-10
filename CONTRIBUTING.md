# 贡献指南

感谢参与《斯普拉遁》简体中文补丁！无论是翻译修正、术语统一、字体调整，还是构建脚本改进，都非常欢迎。

## 基本原则

1. **不要提交二进制素材。** `fonts/`、`game/` 以及任何游戏原始文件、字体文件、打包产物一律不入库。
   构建素材由 `assets/manifest.json` 描述并从 OSS 下载。PR 中出现 `.otf`、`.szs`、`.pack`、`.rpx`、`.bflyt` 等文件会被拒绝。
2. **只提交你自己有权贡献的内容。** 翻译文本由贡献者原创；不要从其他汉化组直接复制译文。
3. **保持构建可复现。** 修改后请本地跑通 `make build && make verify`。

## 开发环境

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

export ASSETS_BASE_URL="https://your-oss.example.com/splatoon1-assets"
make assets                      # 下载并校验字体/游戏素材
```

没有 OSS 访问权限时，可以手动把 `assets/manifest.json` 列出的 7 个文件放到对应路径，
再执行 `make check-assets` 校验。

## 翻译

译文位于 `patch/messages/`：

```
patch/messages/Common/<相对路径>.json
patch/messages/Layout/<相对路径>.json
```

文件格式（schema 2）：

```json
{
  "schema": 2,
  "file": "Weapon/WeaponName_Main.msbt",
  "translations": {
    "Shot_First_00": "新叶射击枪"
  }
}
```

规则速查：

- key 优先使用 MSBT 的 label；没有 label 时使用 `#索引`。
- 保留全部格式占位符，且每个占位符必须出现一次：
  - `{{TAG:g.i.n}}` / `{{/TAG:g.i.n}}`：格式/控制标签；
  - `{{ICON:E1A3.n}}`：图片字图标；
  - `{{CTRL:000A.n}}`：其他控制字符。
- 版本号使用 `{{BUILD_VERSION}}`，由 `version.json` 在构建时写入；版权年份使用
  `{{BUILD_YEAR}}`，由构建时间自动注入。不要在译文里硬编码版本号或年份。
- 需要禁止运行时自动换行的条目（如标题界面版本号、版权行），把 label 写入文件顶层的
  `"no_wrap": [...]`。构建器会跳过自动断行，并把空格替换为不换行空格。
- 占位符顺序可以随语序调整，但不要遗漏闭合标签。
- UI 文本中写 `\n` 表示手动断行，构建器会原样保留；不写则由构建器按原文行数/行宽比例自动断行。
- 对话（`Talk/`、`Narration/`）保持连续，不要在句中自行断行。
- 数字、百分比、计时器等纯格式串不要改写结构，否则运行时会显示异常（例如 `0.\n0%`）。

完整说明见 [`patch/README.md`](patch/README.md)。

### 术语统一

- 新增或修改专有名词时，先搜索 `patch/messages/` 中是否已有译法，避免同一武器/地图出现多种叫法。
- 受保护词组（不能从中间断行的词）维护在 `patch/text/rules.json` 的 `protected_terms`。
  新增较长专有名词时请一并加入。

## 字体与排版

- 三个字体平面：`GambitMain`、`GambitMsg`、`GambitL`，配置在 `patch/fonts/fonts.json`。
- `size`、`stroke`、`baseline` 是整平面共享参数，**不要为了单个字修改**。
- 个别字的位移/跳过用 `patch/fonts/glyph_overrides.json`，例如：

```json
{"planes": {"GambitMain": {"中": {"dx": 0, "dy": -1}}}}
```

- 若某个 BFLYT 动态显示存放在 MSBT 中的文本（模式名、地图名等），需要把对应 MSBT
  加入该平面的 `message_sources`，构建器才会收集这些字符。

## 代码

- Python 3.9+，保持与现有风格一致：标准库优先，无额外依赖（除 `numpy`、`Pillow`）。
- 不引入与机器相关的绝对路径。新增路径参数时通过 CLI 参数或环境变量传入。
- 修改格式解析/打包逻辑时，注意 Wii U 大端、Yaz0 对齐、SARC 对齐、BFFNT cell pitch 等细节。
- 提交前运行：

```bash
python -m compileall tools
make build
make verify
```

## 提交 Pull Request

1. Fork 仓库并从 `main` 创建分支，例如 `fix/stage-name-typo`、`feat/gear-translation`。
2. 只提交相关改动；翻译修正请附上游戏内截图或原文位置，便于校对。
3. 提交信息建议使用 Conventional Commits 前缀：`fix:`, `feat:`, `docs:`, `refactor:`, `ci:`。
4. 在 PR 描述中说明：
   - 改了什么、为什么改；
   - 是否影响字体/排版；
   - 本地构建与校验结果。
5. CI 会自动下载素材并构建。若来自 fork 且无法读取 `ASSETS_BASE_URL`，请附上本地 `make build && make verify` 的输出。

### PR 检查清单

- [ ] 没有提交 `fonts/`、`game/`、`dist/` 或任何二进制文件
- [ ] 占位符数量与原文一致
- [ ] `make build` 无 WARN（或已说明剩余 WARN 的原因）
- [ ] `make verify` 通过
- [ ] 译文术语与现有翻译一致
- [ ] 如新增动态文本，已更新 `message_sources`

## 反馈问题

请在 Issue 中提供：

- 游戏版本与加载方式（SDCafiine / Cemu 等）；
- 出现问题的界面、原文与期望译文；
- 截图（如有）；
- 若为构建问题，附完整命令与报错信息。

## 许可

提交贡献即表示你同意将代码部分以 MIT 协议发布，翻译文本以项目现行方式供社区使用。
请勿提交你无权授权的内容。
