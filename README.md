[简体中文](#简体中文) | [English](#english)

---

# ⚠️ 法律与免责声明 / Legal Disclaimer

### 🇨🇳 中文免责声明
本项目（`stardew-mod-organizer`）是一个用于整理《星露谷物语》(Stardew Valley) 本地 Mod 文件的**纯本地辅助工具**。
- **本工具完全不包含、不打包、不分发任何《星露谷物语》官方游戏本体文件、解包资产或第三方 Mod。**
- 所有分类、重组和扫描操作均基于用户本地已有的、合法获得的 Mod 文件和游戏目录进行。
- 请支持正版游戏，并遵守各第三方 Mod 作者的使用条款与开源协议。

### 🇬🇧 English Disclaimer
This project (`stardew-mod-organizer`) is a **local helper utility** designed solely for organizing local Stardew Valley mod files.
- **This project does NOT include, bundle, or distribute any vanilla Stardew Valley game files, unpacked game assets, or third-party mods.**
- All classification, reorganization, and scanning operations are performed strictly on the user's own locally owned and legally obtained mod files and game directories.
- Please support the official game and respect the terms of use and licenses set by individual third-party mod authors.

---

<a id="简体中文"></a>
# Stardew Valley Mod 自动分类与重组工具 (`stardew-mod-organizer`)

《星露谷物语》Mod 自动分类与重组工具是一个集成了 Windows 桌面图形界面（GUI）与命令行（CLI）的现代化本地工具。旨在帮助玩家高效地对凌乱的 Mod 集合（包括 Content Patcher、Alternative Textures、Fashion Sense、SMAPI 模组、散装 `.png`/`.xnb` 资产，以及各种 `.zip`/`.7z`/`.rar` 压缩包）进行智能识别、分类、去重、资产检查与安全重组。

---

## 🚀 核心功能特性

- **只读试运行与安全复制**：工具默认采用**只读试运行 (Dry-Run)** 模式，绝不修改或删除源文件；确认无误后才会将整理后的结果复制到全新的输出文件夹中。
- **两层 6 大顶层分类架构**：
  - `01_前置与框架` (Frameworks & Prerequisites)
  - `02_功能与辅助` (Utilities & Gameplay Helpers)
  - `03_美化外观` (Cosmetics — 包含 14 个子分类：`01_人物肖像`, `02_人物行走图`, `03_农夫体型与宝宝`, `04_农夫服饰与发型`, `05_家具与室内装潢`, `06_工艺品与农场设施`, `07_植物树木与作物`, `08_建筑与农场外观`, `09_地图与地形`, `10_工具与武器`, `11_物品图标与鱼类`, `12_动物宠物与怪物`, `13_界面UI与字体`, `14_综合美化包`)
  - `04_新增内容与玩法` (New Content & Expansions — 包含 3 个子分类：`01_作物食谱与物品`, `02_新增NPC与大型扩展`, `03_对话与剧情扩展`)
  - `98_原版备份与说明` (Vanilla Backups & Docs)
  - `99_待人工确认` (Needs Manual Review)
- **交互式 HTML 预览报告 (`report.html`)**：生成带预览缩略图、多维筛选、重复项对比及内联人工调整的可视化网页报告。支持将调整结果导出为 `overrides.json`，并在GUI/CLI执行复制前重新加载。
- **一键回滚与撤销清单**：每次复制运行都会生成结构化的撤销清单（`run_*_manifest.json` 及 `.csv`），支持通过 GUI 或 `cli.py --rollback` 安全一键回滚。
- **智能资产检查**：
  - 自动解压各类压缩包（`.zip`, `.7z`, `.rar`）。
  - 离线 `.xnb` 图像与 JSON 反编译（通过可选的 Node.js `tools/xnb_bridge`）。
  - 自动修复韩文 CP949/EUC-KR 乱码文件名。
  - 内置 NPC 别名匹配（包含原版、SVE、East Scarp、Ridgeside Village，并支持从你的游戏 `Mods` 文件夹中自动学习）。

---

## 🛠️ 环境搭建与快速开始

### 1. 环境要求
- 推荐 **Python 3.10+**

### 2. 安装依赖与启动（推荐 Windows 一键流程）
1. **首次运行（只需执行一次）**：直接双击 **`首次运行_一键安装依赖.bat`**，脚本会自动创建独立虚拟环境 `.venv` 并安装 `requirements.txt` 中的所有依赖。
2. **日常启动**：安装完成后，直接双击 **`启动星露谷Mod整理工具.bat`** 即可打开桌面图形界面（GUI）。
3. **排错模式**：如遇异常需要查看控制台日志，请双击 **`调试启动_排错用.bat`**（异常堆栈也会记录到同目录 `crash.log` 中）。
   > 注：两个启动脚本均优先使用 `.venv`，若未创建虚拟环境会自动回退尝试 `venv` 或系统 `pythonw`/`python`。

<details>
<summary>手动命令行安装方式（可选）</summary>

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```
</details>

### 3. 可选依赖
- **Node.js**（用于离线 `.xnb` 反编译）：请进入 `tools/xnb_bridge/` 目录并运行 `npm install`。
- **WinRAR / UnRAR**（用于在 Windows 系统上解压 `.rar` 格式压缩包）。

### 4. 命令行工具 (`cli.py`) 使用示例
- **只读试运行预览（默认）**：
  ```bash
  python cli.py --sources ./my_mods --no-translate
  ```
- **执行安全复制（带人工复核配置文件）**：
  ```bash
  python cli.py --sources ./my_mods --execute --output ./sorted_mods --overrides ./output_preview/overrides.json
  ```
- **一键回滚还原**：
  ```bash
  python cli.py --rollback ./sorted_mods/run_20260101_120000_manifest.json
  ```

---

## 🤖 可选 AI 翻译 API 配置

本工具支持**完全离线运行**，默认不需要任何 API 密钥。

如果您希望在处理韩文 Mod 文件夹时自动进行韩中批量翻译备注，可以进行如下配置：
1. 将 `.env.example` 复制并重命名为 `.env`。
2. 在 `.env` 文件中填入您的密钥：
   ```env
   DEEPSEEK_API_KEY=your_api_key_here
   GEMINI_API_KEY_PRIMARY=your_api_key_here
   PROXY_URL=http://127.0.0.1:7890
   ```
> 💡 **安全提示**：请切勿将包含真实密钥的 `.env` 文件提交到版本控制中（本项目 `.gitignore` 已默认将其忽略）。

---

## 📄 开源许可证

本项目采用 **MIT License** 开源许可证（详见 `LICENSE` 文件，版权所有 `dlsj1`）。

---
---

<a id="english"></a>
# Stardew Valley Mod Auto-Classifier & Reorganizer (`stardew-mod-organizer`)

`stardew-mod-organizer` is a modern local utility featuring both a Windows desktop Graphical User Interface (`gui.py` with drag-and-drop support) and a Command-Line Interface (`cli.py`). It is designed to help players efficiently classify, inspect, deduplicate, and reorganize messy Stardew Valley mod collections (including Content Patcher, Alternative Textures, Fashion Sense, SMAPI mods, loose `.png`/`.xnb` assets, and `.zip`/`.7z`/`.rar` archives).

---

## 🚀 Core Features

- **Read-Only Dry-Run & Safe Copy**: Always scans in read-only mode first and copies organized results into a brand-new output folder. **Never modifies or deletes original source files** by default.
- **2-Level, 6-Top-Group Classification Architecture**:
  - `01_前置与框架` (Frameworks & Prerequisites)
  - `02_功能与辅助` (Utilities & Gameplay Helpers)
  - `03_美化外观` (Cosmetics — 14 sub-categories: `01_人物肖像`, `02_人物行走图`, `03_农夫体型与宝宝`, `04_农夫服饰与发型`, `05_家具与室内装潢`, `06_工艺品与农场设施`, `07_植物树木与作物`, `08_建筑与农场外观`, `09_地图与地形`, `10_工具与武器`, `11_物品图标与鱼类`, `12_动物宠物与怪物`, `13_界面UI与字体`, `14_综合美化包`)
  - `04_新增内容与玩法` (New Content & Expansions — 3 sub-categories: `01_作物食谱与物品`, `02_新增NPC与大型扩展`, `03_对话与剧情扩展`)
  - `98_原版备份与说明` (Vanilla Backups & Docs)
  - `99_待人工确认` (Needs Manual Review)
- **Interactive HTML Review Report (`report.html`)**: Generates a visual HTML report with preview thumbnails, filtering, duplicate comparison, and inline manual adjustments. Export your tweaks as `overrides.json` and load it back into the GUI/CLI before executing the copy.
- **One-Click Rollback & Undo Manifests**: Every copy run outputs structured undo manifests (`run_*_manifest.json` and `.csv`), enabling safe one-click rollback via GUI or `cli.py --rollback`.
- **Smart Asset Inspection**:
  - Automatic archive extraction (`.zip`, `.7z`, `.rar`).
  - Offline `.xnb` image and JSON unpacking (via optional Node.js `tools/xnb_bridge`).
  - Korean CP949/EUC-KR mojibake filename recovery.
  - Built-in NPC alias matching (Vanilla, SVE, East Scarp, Ridgeside Village, plus auto-learning from your game `Mods` folder).

---

## 🛠️ Environment Setup & Quick Start

### 1. Requirements
- Python 3.10+ recommended.

### 2. Install Dependencies & Launch (Recommended One-Click Flow on Windows)
1. **First-time setup (run once)**: Double-click **`首次运行_一键安装依赖.bat`** — it automatically creates a local `.venv` virtual environment and installs all packages in `requirements.txt`.
2. **Daily launch**: Once installed, simply double-click **`启动星露谷Mod整理工具.bat`** to open the desktop GUI.
3. **Troubleshooting launch**: Double-click **`调试启动_排错用.bat`** to see console output (unhandled errors are also written to `crash.log`).
   > Note: Both launcher scripts prefer `.venv` and automatically fall back to `venv` or system `pythonw`/`python` if no virtual environment is found.

<details>
<summary>Manual CLI installation (optional)</summary>

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```
</details>

### 3. Optional Dependencies
- **Node.js** (for offline `.xnb` unpacking): Run `npm install` inside the `tools/xnb_bridge/` directory.
- **WinRAR / UnRAR** (for `.rar` archive extraction support on Windows).

### 4. CLI Usage (`cli.py`) Examples
- **Dry-run preview (default)**:
  ```bash
  python cli.py --sources ./my_mods --no-translate
  ```
- **Safe copy execution with manual overrides**:
  ```bash
  python cli.py --sources ./my_mods --execute --output ./sorted_mods --overrides ./output_preview/overrides.json
  ```
- **Rollback execution**:
  ```bash
  python cli.py --rollback ./sorted_mods/run_20260101_120000_manifest.json
  ```

---

## 🤖 Optional AI Translation API Configuration

The tool works **100% offline** with zero API keys required by default.

If you want automatic batch Korean-to-Chinese translation notes for Korean mod folder names:
1. Copy `.env.example` and rename it to `.env`.
2. Fill in your keys inside the `.env` file:
   ```env
   DEEPSEEK_API_KEY=your_api_key_here
   GEMINI_API_KEY_PRIMARY=your_api_key_here
   PROXY_URL=http://127.0.0.1:7890
   ```
> 💡 **Security Note**: Never commit your actual `.env` file to version control (it is already ignored by `.gitignore`).

---

## 📄 License

This project is licensed under the **MIT License** (see the `LICENSE` file for details, Copyright `dlsj1`).
