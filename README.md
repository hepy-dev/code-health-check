# code-health-check

English | [简体中文](./README.zh-CN.md)

[![CI](https://github.com/hepy-dev/code-health-check/actions/workflows/ci.yml/badge.svg)](https://github.com/hepy-dev/code-health-check/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.9%2B%20%C2%B7%20Zero%20Deps-111827)
[![License: MIT](https://img.shields.io/badge/License-MIT-0f766e.svg)](./LICENSE)

A strictly read-only **Agent Skill** (`SKILL.md`) paired with a zero-dependency Python metrics scanner (`scripts/scan.py`) that audits codebase bloat, Git churn hotspots, duplicate implementations, legacy debt, and test realism—with built-in anti-anchoring rules and cooldown circuit breakers.

> **Managing multiple repositories?** Pair this skill with **[RepoPulse](https://github.com/hepy-dev/RepoPulse)**—a lightweight (~1.2 MB) native macOS dashboard that aggregates workspace-wide Git pulse, checkup cooldowns, and `CODE_HEALTH.md` ledgers across all your local repos.

## What It Audits

- **Codebase Size & Oversized Files**: Separates production logic code from tests, stylesheets, lockfiles, and generated artifacts; highlights `>= 500L` / `>= 1000L` files and flat congested directories.
- **Git Churn Hotspots & Cooldown Status**: Tracks all-time and recent commit churn, cross-matches oversized high-churn files, excludes `(health)` / `[health]` checkup commits from self-triggering hotspots, and enforces cooldown brakes.
- **Debt & Orphan Clues**: Surfaces `legacy`/`deprecated`/`FIXME`/`HACK` concentrations, potentially unreferenced cold modules, cross-directory duplicate stems, and empty directories for human/agent verification.
- **Test Realism Signals**: Flags `.skip`/`@skip`, mock-heavy tests vs. real tmpdir I/O tests, and how often recent production commits were accompanied by test updates.

## Sample Scanner Output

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

## Quick Start

### 1. Install as an Agent Skill

Compatible with coding agents that support the open `SKILL.md` standard (Antigravity, Claude Code, Codex, Cursor, etc.):

```bash
git clone https://github.com/hepy-dev/code-health-check.git ~/.agents/skills/code-health-check
```

Then ask your coding agent in a **fresh read-only session**:

> Run a read-only `code-health-check` on `/path/to/your-project`.

*(Note: `SKILL.md` is authored in Simplified Chinese to produce crisp, plain-language Chinese audit reports, while `scripts/scan.py` works on codebases in any language.)*

### 2. Run the Scanner Standalone (CLI)

No installation or virtual environment required—uses only the Python 3.9+ standard library:

```bash
python3 scripts/scan.py /path/to/your-project --recent 30
```

## Conventions (`CODE_HEALTH.md` & `(health)` Commits)

When you approve remediation or want to archive a healthy baseline after an audit, the skill writes a concise ledger entry at the project root (`CODE_HEALTH.md`) and tags the commit with `(health)` or `[health]` (e.g., `refactor(health): ...`, `chore(health): ...`, `docs(health): ...`, excluding `feat(health)`):

```markdown
# 代码体检台账

## 已豁免 / 暂不动清单
- `src/core/legacy-adapter.ts`（~650L）：稳定存量模块，近期无缺陷；下次改到该链路时再拆分

## 历次记录
- **2026-12-13** | `增量健康` | 业务 14,820L · 测试比 42.4% · 胖文件 4 · 静检通过 | 落地：拆分热点模块并补齐边界单测 | 延后：无
```

Both `scripts/scan.py` and **[RepoPulse](https://github.com/hepy-dev/RepoPulse)** read these two lightweight signals to calculate post-checkup commit counts and cooldown state.

## Design Decisions

1. **Anti-Self-Review & Anti-Anchoring Protocol**: Agents that just wrote code suffer from confirmation bias, and reading `CODE_HEALTH.md` first anchors judgment to old verdicts. `SKILL.md` explicitly prefers a fresh read-only session and enforces reading `CODE_HEALTH.md` *last*, only after independent code verification completes.
2. **Cooldown Circuit Breakers Against Recursive Refactoring**: Without guardrails, health-check cleanups themselves generate Git churn that triggers another health check. `scan.py` filters `(health)` / `[health]` commits out of churn hotspots, issues a cooldown notice below 5 new production commits, and triggers a hard early-stop warning after `>= 2` consecutive health commits with zero feature changes.
3. **Zero-Dependency Python 3.9+ Standard Library**: `scripts/scan.py` inspects JS/TS, Python, Go, Rust, Swift, Java, C/C++, and CSS/SCSS codebases without `pip install`, honors `.gitignore` via `git ls-files`, skips lockfiles/generated artifacts, and guards against oversized binary/media files.
4. **Strictly Read-Only Audit Boundary**: During inspection, neither `scan.py` nor the skill modifies files, runs heavy production builds, or touches restricted cloud-drive paths (`~/Library/Mobile Documents/com~apple~CloudDocs` and symlinks pointing to it).

## Verification

```bash
python3 -m py_compile scripts/scan.py tests/test_scan.py
python3 -m unittest discover -s tests -v
```

## Uninstall

```bash
rm -rf ~/.agents/skills/code-health-check
```

## License

[MIT](./LICENSE)
