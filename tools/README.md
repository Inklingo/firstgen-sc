# 工具链

## 主入口

```bash
python tools/patch_tool.py apply \
  --game <原游戏 content 目录> --patch patch --fonts fonts --out dist

python tools/patch_tool.py verify --out dist
```

## 核心模块

| 文件 | 作用 |
|---|---|
| `patch_tool.py` | 读 patch、应用 MSBT 翻译、扫描 BFLYT、构建字体、打包 |
| `build_version.py` | 解析 `version.json`，按 release / snapshot / modified 通道生成版本串 |
| `fetch_assets.py` | 从 OSS 下载构建素材并校验 SHA-256 |
| `szs_tool.py` | Yaz0 + SARC 解包/打包（大端 Wii U） |
| `msbt_tool.py` | MSBT v3 解析/重建（Wii U / Switch） |
| `bffnt_edit.py` | Cafe BFFNT 解析、BC4/GX2 解码、基线字体重建 |
| `scan_layout_fonts.py` | 扫描 BFLYT 字体/文本（被 patch_tool 调用） |

版本串示例：

```bash
python tools/patch_tool.py apply ... --channel release   # 1.0.0-SR
python tools/patch_tool.py apply ... --channel auto      # 1a2b3c-S / 1a2b3c-SM
python tools/patch_tool.py apply ... --build-label 1.0.0-TR
```

