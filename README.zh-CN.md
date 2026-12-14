# code-health-check

[English](./README.md) | 简体中文

[![CI](https://github.com/hepy-dev/code-health-check/actions/workflows/ci.yml/badge.svg)](https://github.com/hepy-dev/code-health-check/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.9%2B%20%C2%B7%20Zero%20Deps-111827)
[![License: MIT](https://img.shields.io/badge/License-MIT-0f766e.svg)](./LICENSE)

一套严格只读的 **AI Coding Agent 代码体检技能（`SKILL.md`）** 与 **零依赖 Python 工程体检扫描脚本（`scripts/scan.py`）**，用于周期性盘点代码体量、胖文件、Git 修改热点、重复实现、历史兼容债与测试真实度，内置防锚定顺序与防套娃冷却期刹车机制。

> **同时维护多个本地项目？** 推荐配合 **[RepoPulse](https://github.com/hepy-dev/RepoPulse)** 使用——约 1.2 MB 的原生 macOS 轻量工作区看板，自动聚合所有本地仓库的 Git 活跃脉搏、体检冷却进度与 `CODE_HEALTH.md` 历次台账。

## 核心能力

- **体量与胖文件透视**：精准区分业务逻辑代码、测试代码、样式文件、锁文件与生成产物，标出 `>= 500 行` / `>= 1000 行` 胖文件及平铺拥挤目录。
- **Git 热点与冷却期判定**：统计全历史与近期修改热点，交叉预警“又胖又高频改”的风险文件；自动识别 `(health)` / `[health]` 体检提交并从热点中剔除，防止整改自激死循环。
- **债务与孤岛线索**：初筛 `legacy` / `deprecated` / `FIXME` / `HACK` 集中区、疑似零引用孤岛文件、跨目录同名重复实现与空目录，配合人工/Agent 二次复核剔除误报。
- **测试真实度体检**：统计 `.skip` / `@skip` 跳过测试、Mock 占比与真实临时目录 IO 测试覆盖，以及近期业务提交同步补测的比例。

## 扫描脚本输出示例

```text
=== Code Health Scan: /path/to/my-app ===
体检台账: 根目录存在 CODE_HEALTH.md（防锚定：请先独立完成代码复核，最后一步再读取对照）

[1] 体量与胖文件
业务代码 (不含样式): 64 files / 14,820 lines
测试代码: 18 files / 6,290 lines (测试/业务行数比: 42.4%)
业务文件行数分布: <200=38, 200-499=22, 500-999=4, >=1000=0
依赖统计: package.json: dependencies=9, devDependencies=12

[2] Git 修改热点
提交总数 (不含 merge): 148 | 时间跨度: 2026-08-10 .. 2026-12-13
上次体检记录 (health): 2026-11-25 a4f91c2 "refactor(health): split runner" | 其后新增业务提交: 7 次 (总提交 9 次) | 历史 health 提交共 2 次 (已从热点统计中剔除)
交叉热点预警 (不含 health 提交; 行数>=500 且 进入全历史Top10且>=5次 或 近期修改>=3次):
  src/lib/pipeline-runner.ts: 684 lines | 全历史 14x | 近期 4x

[3] 债务与退场痕迹
业务代码兼容/债务词命中（仅作线索，需人工区分在役兼容与可删死代码）: legacy: 2 hits (1 files) | deprecated: 0 hits (0 files) | FIXME: 1 hits (1 files) | HACK: 0 hits (0 files) | TODO: 3 hits (2 files)
疑似零引用孤岛文件 Top 8（仅作冷线索，需排除框架路由/动态加载/独立入口）:
  无明显孤岛线索。

[4] 测试真实度初筛
跳过测试 (.skip / @skip): 0 处 (分布在 0 个测试文件)
Mock/Stub 命中: 3/18 个测试文件（其中含真实 tmpdir IO: 9 个，纯逻辑/前端项目为 0 属正常）
最近 30 次提交中改过业务代码的共 19 次，其中同步改动测试 14 次 (73.7%)
```

## 快速开始

### 1. 作为 Agent Skill 安装

遵循开放 `SKILL.md` 规范，可直接用于 Antigravity、Claude Code、Codex、Cursor 等支持 Skills 的编码 Agent：

```bash
git clone https://github.com/hepy-dev/code-health-check.git ~/.agents/skills/code-health-check
```

安装后，在**全新只读会话**中向 Agent 发起即可：

> 请对 `/path/to/your-project` 执行一次只读 `code-health-check` 代码体检。

### 2. 作为独立只读 CLI 运行

纯 Python 3.9+ 标准库实现，无需 `pip install` 或虚拟环境：

```bash
python3 scripts/scan.py /path/to/your-project --recent 30
```

## 台账与提交标记约定

体检完成并在你明确确认执行优化（或仅存档健康基线）后，会在项目根目录维护极简台账 `CODE_HEALTH.md`，同时提交遵循 `(health)` / `[health]` 标记（如 `refactor(health): ...`、`chore(health): ...`、`docs(health): ...`，刻意排除 `feat(health)`）：

```markdown
# 代码体检台账

## 已豁免 / 暂不动清单
- `src/core/legacy-adapter.ts`（~650L）：稳定存量模块，近期无缺陷；下次改到该链路时再拆分

## 历次记录
- **2026-12-13** | `增量健康` | 业务 14,820L · 测试比 42.4% · 胖文件 4 · 静检通过 | 落地：拆分热点模块并补齐边界单测 | 延后：无
```

`scripts/scan.py` 与配套桌面看板 **[RepoPulse](https://github.com/hepy-dev/RepoPulse)** 均基于这两项轻量约定松耦合协作，自动追踪距上次体检的新增提交数与冷却期。

## 设计取舍（Design Decisions）

1. **防自查滤镜 + 防台账锚定顺序**：刚写完代码的同会话容易带滤镜，先读历史台账则容易被旧结论带偏。`SKILL.md` 约定首选独立只读新会话，并强制把读取 `CODE_HEALTH.md` 放在独立核查完代码后的最后一步对照。
2. **冷却期刹车，彻底杜绝“体检套娃”**：体检重构本身会产生提交热点，若不隔离会连锁触发下一轮体检。`scan.py` 自动从热点中剔除 `(health)` / `[health]` 提交，新增业务提交 `< 5` 次给出冷却提示，连续 `>= 2` 次体检且 0 新增业务代码则直接早停封口。
3. **纯标准库零依赖跨语言扫描**：`scripts/scan.py` 仅依赖 Python 3.9+ 标准库，支持 JS/TS、Python、Go、Rust、Swift、Java、C/C++ 等多栈项目，通过 `git ls-files` 自动尊重 `.gitignore`，跳过锁文件与超大产物。
4. **严格只读红线与禁区隔离**：体检分析阶段绝不修改业务代码、测试或 `CODE_HEALTH.md`，不触发重型构建或 E2E；显式拦截符号链接与受限云盘路径（`~/Library/Mobile Documents/com~apple~CloudDocs`）。

## 验证与单测

```bash
python3 -m py_compile scripts/scan.py tests/test_scan.py
python3 -m unittest discover -s tests -v
```

## 卸载

```bash
rm -rf ~/.agents/skills/code-health-check
```

## 开源协议

[MIT](./LICENSE)
