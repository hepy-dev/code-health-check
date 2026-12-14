import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import scan  # noqa: E402


class TestScan(unittest.TestCase):
    GIT_TEST_ENV = {
        "GIT_AUTHOR_NAME": "Tester",
        "GIT_AUTHOR_EMAIL": "tester@example.com",
        "GIT_COMMITTER_NAME": "Tester",
        "GIT_COMMITTER_EMAIL": "tester@example.com",
    }

    def _git(self, root, *args, commit_date=None):
        env = {**os.environ, **self.GIT_TEST_ENV}
        if commit_date:
            stamp = f"{commit_date}T12:00:00+0000"
            env["GIT_AUTHOR_DATE"] = stamp
            env["GIT_COMMITTER_DATE"] = stamp
        res = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"git {args} failed: {res.stderr}")
        return res

    def _commit_file(self, root, rel, content, message, commit_date=None):
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        self._git(root, "add", rel)
        self._git(root, "commit", "-m", message, commit_date=commit_date)

    def _run_scan(self, target):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "scan.py"), str(target)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_root_only_skip_dirs_keeps_models_and_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel, body in (
                ("models/user_model.py", "class User:\n    pass\n"),
                ("tools/helper_tool.py", "def run():\n    return 1\n"),
                ("src/app.py", "def main():\n    return 0\n"),
                ("data/seed.py", "SEED = [1, 2, 3]\n"),
                ("scratch/experiment.py", "print('tmp')\n"),
            ):
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body, encoding="utf-8")

            metrics = scan.walk_codebase(str(root))
            prod_rels = {rel for _, rel, _ in metrics["prod_files"]}

            self.assertIn("models/user_model.py", prod_rels)
            self.assertIn("tools/helper_tool.py", prod_rels)
            self.assertIn("src/app.py", prod_rels)
            self.assertNotIn("data/seed.py", prod_rels)
            self.assertNotIn("scratch/experiment.py", prod_rels)
            self.assertEqual(sorted(metrics["skipped_root_dirs"]), ["data", "scratch"])

    def test_orphan_detection_flags_test_only_and_skips_dynamic_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {
                "src/dead_only_tested.py": "def dead_only_tested():\n    return 1\n",
                "src/truly_unused.py": "def helper_x():\n    return 2\n",
                "src/active_worker.py": "def run_worker():\n    return 3\n",
                "src/main.py": "from active_worker import run_worker\n",
                "src/docker_svc.py": "def serve():\n    return 4\n",
                "app/items/[id].tsx": "export default function ItemPage() { return null; }\n",
                "components/Card.stories.tsx": "export const Primary = {};\n",
                "Dockerfile": 'CMD ["python", "src/docker_svc.py"]\n',
                "tests/test_dead.py": "from dead_only_tested import dead_only_tested\n",
            }
            for rel, body in files.items():
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body, encoding="utf-8")

            metrics = scan.walk_codebase(str(root))
            _, _, extra_token_sets = scan.scan_manifests(str(root))
            for tset in extra_token_sets:
                for t in tset:
                    metrics["prod_doc_freq"][t] += 1

            orphans = scan._find_orphan_candidates(
                metrics["prod_files"],
                metrics["prod_doc_freq"],
                metrics["test_doc_freq"],
                metrics["self_mentioned_stems"],
            )
            orphan_map = {rel: test_refs for _, rel, test_refs in orphans}

            self.assertEqual(orphan_map.get("src/dead_only_tested.py"), 1)
            self.assertEqual(orphan_map.get("src/truly_unused.py"), 0)
            self.assertNotIn("src/active_worker.py", orphan_map)
            self.assertNotIn("src/docker_svc.py", orphan_map)
            self.assertNotIn("app/items/[id].tsx", orphan_map)
            self.assertNotIn("components/Card.stories.tsx", orphan_map)

    def test_mock_regex_ignores_fixture_objects(self):
        non_mocks = [
            "const a = mock.id; const b = mock.status;",
            "assert mock.name == 'alice'",
            "user_mock.value = 42",
        ]
        for snippet in non_mocks:
            self.assertIsNone(scan.MOCK_RE.search(snippet), f"unexpected match: {snippet}")

        # Split mock API tokens so self-scanning this test file stays clean.
        real_mocks = [
            "vi." + "mock('./api')",
            "jest." + "spyOn(svc, 'fetch')",
            "mock." + "patch('pkg.mod.fn')",
            "mock." + "Magic" + "Mock()",
            "mocker." + "patch('pkg.mod.fn')",
            "@" + "patch('pkg.mod.fn')",
            "def test_env(" + "monkey" + "patch): pass",
            "sinon." + "stub(client, 'get')",
        ]
        for snippet in real_mocks:
            self.assertIsNotNone(scan.MOCK_RE.search(snippet), f"missed match: {snippet}")

    def test_parse_gomod_deps_splits_direct_and_indirect(self):
        gomod = "\n".join(
            [
                "module example.com/app",
                "",
                "go 1.22",
                "",
                "require (",
                "    github.com/gin-gonic/gin v1.9.1",
                "    // comment inside require block",
                "    golang.org/x/sys v0.15.0 // indirect",
                "    golang.org/x/text v0.14.0 // indirect",
                ")",
                "",
                "require github.com/pkg/errors v0.9.1",
                "require github.com/indirect/single v0.1.0 // indirect",
            ]
        )
        self.assertEqual(scan._parse_gomod_deps(gomod), (2, 3, True))

        empty_then_single = "\n".join(
            [
                "module example.com/empty",
                "require ()",
                "require(",
                "    example.com/a v1.0.0",
                ")",
            ]
        )
        self.assertEqual(scan._parse_gomod_deps(empty_then_single), (1, 0, True))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "go.mod").write_text(gomod, encoding="utf-8")
            dep_parts, _, _ = scan.scan_manifests(str(root))
            self.assertIn("go.mod: 2 direct, 3 indirect", dep_parts)

            (root / "go.mod").write_text(empty_then_single, encoding="utf-8")
            dep_parts_direct_only, _, _ = scan.scan_manifests(str(root))
            self.assertIn("go.mod: 1 modules", dep_parts_direct_only)

    def test_parse_pyproject_and_cargo_deps(self):
        pep621 = "\n".join(
            [
                "[project]",
                'name = "demo"',
                'dependencies = ["requests>=2.31", "pydantic>=2"]',
            ]
        )
        self.assertEqual(scan._parse_pyproject_deps(pep621), (2, True))

        poetry = "\n".join(
            [
                "[tool.poetry.dependencies]",
                'python = "^3.9"',
                'httpx = "^0.27"',
                'rich = "^13.0"',
            ]
        )
        self.assertEqual(scan._parse_pyproject_deps(poetry), (2, True))
        self.assertEqual(scan._parse_pyproject_deps('[project]\nname = "bare"\n'), (0, False))

        cargo = "\n".join(
            [
                "[package]",
                'name = "demo"',
                "[dependencies]",
                'serde = "1.0"',
                'tokio = { version = "1", features = ["full"] }',
                "# comment",
            ]
        )
        self.assertEqual(scan._parse_cargo_deps(cargo), (2, True))
        self.assertEqual(scan._parse_cargo_deps('[package]\nname = "none"\n'), (0, False))

        # Malformed non-dict sections should never crash tomllib path.
        self.assertEqual(scan._parse_pyproject_deps('project = "oops"\ntool = []\n'), (0, False))

    def test_parse_pyproject_and_cargo_regex_fallback_without_tomllib(self):
        pep621_extras = "\n".join(
            [
                "[project]",
                'name = "demo"',
                "dependencies = [",
                '    # "commented-out>=1.0",',
                '    "uvicorn[standard]>=0.30",  # inline comment with "quotes" and ]',
                "    'fastapi[all]>=0.110',",
                '    "pydantic>=2",',
                "]",
            ]
        )
        poetry = "\n".join(
            [
                "[tool.poetry.dependencies]",
                'python = "^3.9"',
                'httpx = "^0.27"',
                'rich = { version = "^13.0", extras = ["jupyter"] }',
            ]
        )
        cargo = "\n".join(
            [
                "[package]",
                'name = "demo"',
                "[dependencies]",
                'serde = "1.0"',
                'tokio = { version = "1", features = ["full"] }',
                "# comment",
            ]
        )
        orig_tomllib = scan.tomllib
        try:
            scan.tomllib = None
            self.assertEqual(scan._parse_pyproject_deps(pep621_extras), (3, True))
            self.assertEqual(
                scan._parse_pyproject_deps('[project]\ndependencies = []\n'), (0, True)
            )
            self.assertEqual(scan._parse_pyproject_deps(poetry), (2, True))
            self.assertEqual(scan._parse_cargo_deps(cargo), (2, True))
        finally:
            scan.tomllib = orig_tomllib

    def test_is_test_file_and_duplicate_basenames(self):
        for rel in (
            "src/foo.test.ts",
            "src/foo.spec.tsx",
            "pkg/foo_test.go",
            "lib/foo_spec.rb",
            "tests/helper.py",
            "Tests/AppTests.swift",
            "Sources/ScannerTests.swift",
            "src/UserServiceTest.java",
            "src/__tests__/bar.js",
            "test_utils.py",
        ):
            self.assertTrue(scan.is_test_file(rel, os.path.basename(rel)), rel)

        for rel in (
            "src/app.py",
            "src/contest.py",
            "src/latest.ts",
            "src/ABTest.tsx",
            "Sources/Latest.swift",
        ):
            self.assertFalse(scan.is_test_file(rel, os.path.basename(rel)), rel)

        prod_files = [
            (10, "a/index.ts", ".ts"),
            (10, "b/index.ts", ".ts"),
            (10, "a/types.ts", ".ts"),
            (10, "b/types.ts", ".ts"),
            (20, "a/formatter.ts", ".ts"),
            (30, "b/formatter.ts", ".ts"),
            (15, "c/unique.ts", ".ts"),
        ]
        dups = scan._find_duplicate_basenames(prod_files)
        self.assertEqual(len(dups), 1)
        cnt, max_lines, fn_low, items = dups[0]
        self.assertEqual(cnt, 2)
        self.assertEqual(max_lines, 30)
        self.assertEqual(fn_low, "formatter.ts")
        self.assertEqual(items, [(30, "b/formatter.ts"), (20, "a/formatter.ts")])

    def test_cli_end_to_end_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {
                "go.mod": (
                    "module example.com/smoke\n\n"
                    "require (\n"
                    "    example.com/direct v1.0.0\n"
                    "    example.com/indirect v1.0.0 // indirect\n"
                    ")\n"
                ),
                "pkg/dead_helper.py": "def dead_helper():\n    return 1\n",
                "pkg/live_helper.py": "def live_helper():\n    return 2\n",
                "pkg/main.py": "from live_helper import live_helper\n",
                "models/domain.py": "from live_helper import live_helper\nclass Domain:\n    pass\n",
                "tests/test_dead_helper.py": "from dead_helper import dead_helper\n",
            }
            for rel, body in files.items():
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body, encoding="utf-8")

            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "scan.py"), str(root)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("go.mod: 1 direct, 1 indirect", proc.stdout)
            self.assertIn("pkg/dead_helper.py [仅被 1 个测试文件引用]", proc.stdout)
            self.assertIn("models", proc.stdout)

    def test_walk_codebase_respects_gitignore_in_git_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_res = subprocess.run(
                ["git", "init", str(root)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            (root / ".gitignore").write_text(
                "\n".join(
                    [
                        ".worktrees/",
                        "playwright-report/",
                        "apps/web/public/",
                        "ignored_local.py",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            files = {
                "src/main.py": "def main():\n    return 1\n",
                "src/util.py": "def util():\n    return 2\n",
                "src/deleted_later.py": "def temp():\n    return 3\n",
                ".worktrees/feat/src/main.py": "def stale():\n    return 4\n",
                "playwright-report/index.js": "console.log('report');\n",
                "apps/web/public/bundle.js": "console.log('bundle');\n",
                "ignored_local.py": "SECRET = 1\n",
            }
            for rel, body in files.items():
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body, encoding="utf-8")

            add_res = subprocess.run(
                ["git", "-C", str(root), "add", "src/deleted_later.py"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(add_res.returncode, 0, add_res.stderr)
            os.unlink(root / "src/deleted_later.py")
            os.symlink(root / "src/main.py", root / "src/link.py")

            metrics = scan.walk_codebase(str(root))
            prod_rels = {rel for _, rel, _ in metrics["prod_files"]}

            self.assertTrue(metrics["used_git_ls_files"])
            self.assertEqual(prod_rels, {"src/main.py", "src/util.py"})

    def test_walk_codebase_skips_and_reports_oversized_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir(parents=True, exist_ok=True)
            (root / "db").mkdir(parents=True, exist_ok=True)
            (root / "src/app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
            oversize = scan.MAX_CODE_FILE_BYTES + 1024
            (root / "db/huge_seed.sql").write_bytes(b"SELECT 1;\n" * (oversize // 10 + 1))

            metrics = scan.walk_codebase(str(root))
            prod_rels = {rel for _, rel, _ in metrics["prod_files"]}
            oversized_rels = [rel for _, rel in metrics["oversized_files"]]

            self.assertIn("src/app.py", prod_rels)
            self.assertNotIn("db/huge_seed.sql", prod_rels)
            self.assertEqual(oversized_rels, ["db/huge_seed.sql"])

            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "scan.py"), str(root)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("已跳过超大代码文件", proc.stdout)
            self.assertIn("db/huge_seed.sql", proc.stdout)

    def test_orphan_detection_skips_go_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {
                "cmd/server/main.go": "package main\nfunc main() {}\n",
                "internal/user/user_repository.go": "package user\nfunc Find() {}\n",
                "internal/user/order_handler.go": "package user\nfunc Handle() {}\n",
                "internal/billing/invoice_service.go": "package billing\nfunc Bill() {}\n",
                "Sources/App/DateFormatting+Extensions.swift": "struct DateFmt {}\n",
                "pkg/unused_py_helper.py": "def noop():\n    return None\n",
            }
            for rel, body in files.items():
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body, encoding="utf-8")

            metrics = scan.walk_codebase(str(root))
            orphans = scan._find_orphan_candidates(
                metrics["prod_files"],
                metrics["prod_doc_freq"],
                metrics["test_doc_freq"],
                metrics["self_mentioned_stems"],
            )
            orphan_rels = {rel for _, rel, _ in orphans}
            self.assertEqual(orphan_rels, {"pkg/unused_py_helper.py"})

        with tempfile.TemporaryDirectory() as go_tmp:
            go_root = Path(go_tmp)
            for rel in (
                "cmd/server/main.go",
                "internal/user/user_repository.go",
                "internal/user/order_handler.go",
                "internal/billing/invoice_service.go",
            ):
                p = go_root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("package demo\nfunc Run() {}\n", encoding="utf-8")

            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "scan.py"), str(go_root)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("已跳过 Go 等按包导入语言的文件名孤岛初筛", proc.stdout)

    def test_is_health_commit_and_ledger_detection(self):
        positives = [
            "refactor(health): split parser",
            "chore(health): remove unused files",
            "docs(health): 记录代码体检（整体健康）",
            "fix(health)!: tighten boundary assertions",
            "TEST(HEALTH)：补齐断言",
            "[health] 清理死代码",
            "【health】记录代码体检",
            "清理残留 [health]",
            "(health) 清理死代码",
        ]
        for subj in positives:
            self.assertTrue(scan.is_health_commit(subj), f"should match: {subj}")

        negatives = [
            "feat(health): add /healthz endpoint",
            "feat: add health check",
            "fix: update user (health) status",
            "chore: routine update",
            "",
        ]
        for subj in negatives:
            self.assertFalse(scan.is_health_commit(subj), f"should not match: {subj}")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(scan.has_code_health_ledger(str(root)))

            target = root / "OTHER.md"
            target.write_text("# other\n", encoding="utf-8")
            os.symlink(target, root / "CODE_HEALTH.md")
            self.assertFalse(scan.has_code_health_ledger(str(root)))

            os.unlink(root / "CODE_HEALTH.md")
            (root / "CODE_HEALTH.md").write_text("# 代码体检台账\n", encoding="utf-8")
            self.assertTrue(scan.has_code_health_ledger(str(root)))

    def test_health_commits_excluded_from_hotspots_and_report_cooldown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._git(root, "init")

            base_lines = [f"VAL_{i} = {i}" for i in range(520)]

            self._commit_file(
                root, "src/big_engine.py", "\n".join(base_lines) + "\n", "feat: init big engine"
            )
            self._commit_file(
                root,
                "src/big_engine.py",
                "\n".join(base_lines + ["A = 1"]) + "\n",
                "refactor(health): split helper a",
            )
            self._commit_file(
                root,
                "src/big_engine.py",
                "\n".join(base_lines + ["A = 1", "B = 2"]) + "\n",
                "refactor(health): split helper b",
            )
            self._commit_file(
                root,
                "src/big_engine.py",
                "\n".join(base_lines + ["A = 1", "B = 2", "C = 3"]) + "\n",
                "[health] 清理未用导入",
            )
            self._commit_file(
                root,
                "CODE_HEALTH.md",
                "# 代码体检台账\n\n## 历次记录\n- **2026-11-23** | `整体健康`\n",
                "docs(health): 记录代码体检（整体健康）",
            )
            self._commit_file(root, "README.md", "# Demo\n", "docs: update readme")

            (root / "src/big_engine.py").write_text(
                "\n".join(base_lines + ["A = 1", "B = 2", "C = 3", "D = 4"]) + "\n",
                encoding="utf-8",
            )
            (root / "tests").mkdir(parents=True, exist_ok=True)
            (root / "tests/test_engine.py").write_text(
                "def test_ok():\n    assert True\n", encoding="utf-8"
            )
            self._git(root, "add", "src/big_engine.py", "tests/test_engine.py")
            self._git(root, "commit", "-m", "feat: update engine option")

            out = self._run_scan(root)
            self.assertIn("体检台账: 根目录存在 CODE_HEALTH.md（防锚定", out)
            self.assertIn('docs(health): 记录代码体检（整体健康）"', out)
            self.assertIn("其后新增业务提交: 1 次 (总提交 2 次)", out)
            self.assertIn("历史 health 提交共 4 次 (已从热点统计中剔除)", out)
            self.assertIn("交叉热点预警 (不含 health 提交;", out)
            self.assertIn("  无命中文件。", out)
            self.assertIn("已排除 4 次 health 提交", out)
            self.assertIn(
                "改过业务代码的共 2 次（已排除 4 次 health 提交），其中同步改动测试 1 次 (50.0%)",
                out,
            )

            # Adding a 3rd real business commit on the >=500L file should trigger hotspot
            # and annotate the 3 excluded health refactors without double-counting them.
            self._commit_file(
                root,
                "src/big_engine.py",
                "\n".join(base_lines + ["A = 1", "B = 2", "C = 3", "D = 4", "E = 5"]) + "\n",
                "fix: handle empty input",
            )
            out2 = self._run_scan(root)
            self.assertIn("其后新增业务提交: 2 次 (总提交 3 次)", out2)
            self.assertIn("src/big_engine.py:", out2)
            self.assertIn("全历史 3x | 近期 3x (+近期体检重构 3x，不计入预警)", out2)
            self.assertIn("[冷却期提示] 距上次体检仅新增 2 次业务提交", out2)
            self.assertNotIn("[冷却期预警]", out2)

    def test_cooldown_warning_prompt_and_exit_thresholds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._git(root, "init")
            self._commit_file(root, "src/app.py", "X = 1\n", "feat: initial app")

            # Single health commit with 0 business commits since -> prompt, not strong warning
            self._commit_file(root, "src/app.py", "X = 2\n", "fix(health): tighten validation")
            out_single = self._run_scan(root)
            self.assertIn("[冷却期提示] 距上次体检仅新增 0 次业务提交", out_single)
            self.assertNotIn("[冷却期预警]", out_single)

            # Second health commit (even with non-prod docs commits around it) -> strong warning
            self._commit_file(root, "README.md", "# Notes\n", "docs: add note")
            self._commit_file(root, "src/app.py", "X = 3\n", "refactor(health): split handler")
            self._commit_file(root, "README.md", "# Notes v2\n", "docs: update note")
            out_streak = self._run_scan(root)
            self.assertIn("[冷却期预警] 已连续 2 次体检/整改提交且期间无新增业务代码", out_streak)
            self.assertNotIn("[冷却期提示]", out_streak)

            # 1..4 business commits since last health commit -> regular cooldown prompt
            for i in range(1, scan.COOLDOWN_PROD_COMMITS):
                self._commit_file(root, "src/app.py", f"X = {10 + i}\n", f"feat: step {i}")
            out_near = self._run_scan(root)
            self.assertIn(
                f"[冷却期提示] 距上次体检仅新增 {scan.COOLDOWN_PROD_COMMITS - 1} 次业务提交",
                out_near,
            )
            self.assertNotIn("[冷却期预警]", out_near)

            # Reaching COOLDOWN_PROD_COMMITS clears both cooldown notices
            self._commit_file(root, "src/app.py", "X = 99\n", "feat: reach threshold")
            out_clear = self._run_scan(root)
            self.assertIn(f"其后新增业务提交: {scan.COOLDOWN_PROD_COMMITS} 次", out_clear)
            self.assertNotIn("[冷却期预警]", out_clear)
            self.assertNotIn("[冷却期提示]", out_clear)

    def test_read_latest_ledger_date_ignores_exemptions_invalid_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(scan.read_latest_ledger_date(str(root)))

            target = root / "OTHER.md"
            target.write_text("## 历次记录\n- **2026-12-20** | `整体健康`\n", encoding="utf-8")
            os.symlink(target, root / "CODE_HEALTH.md")
            self.assertIsNone(scan.read_latest_ledger_date(str(root)))
            os.unlink(root / "CODE_HEALTH.md")

            (root / "CODE_HEALTH.md").write_text(
                "\n".join(
                    [
                        "# 代码体检台账",
                        "",
                        "## 已豁免 / 暂不动清单",
                        "- `legacy.ts`：2026-12-30 复核时再评估",
                        "",
                        "## 历次记录",
                        "- **2026-12-10** | `增量健康` | 落地：无 | 延后：无",
                        "- **2026-12-12** | `整体稳但有局部积重` | 落地：修边界 | 延后：无",
                        "- **2026-02-31** | impossible calendar date should be ignored",
                        "- **2026-13-40** | invalid date should be ignored",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            self.assertEqual(scan.read_latest_ledger_date(str(root)), "2026-12-12")

            # English section titles should also ignore Exemptions and read History.
            (root / "CODE_HEALTH.md").write_text(
                "\n".join(
                    [
                        "# Code Health Ledger",
                        "",
                        "## Exemptions",
                        "- `legacy.ts`: revisit on 2027-01-15",
                        "",
                        "## History",
                        "- **2026-12-11** | `Healthy` | Done: none",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            self.assertEqual(scan.read_latest_ledger_date(str(root)), "2026-12-11")

            (root / "CODE_HEALTH.md").write_text(
                "# 代码体检台账\n\n## 已豁免 / 暂不动清单\n- `legacy.ts`：2026-12-30 复核\n",
                encoding="utf-8",
            )
            self.assertIsNone(scan.read_latest_ledger_date(str(root)))

            (root / "CODE_HEALTH.md").write_text(
                "# 代码体检台账\n\n## 备注\n- 2026-11-15 baseline snapshot\n",
                encoding="utf-8",
            )
            self.assertEqual(scan.read_latest_ledger_date(str(root)), "2026-11-15")

    def test_ledger_date_anchors_cooldown_when_missing_or_newer_than_health_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._git(root, "init")

            # Case 1: No (health) commits yet, only CODE_HEALTH.md ledger date
            self._commit_file(root, "src/app.py", "X = 1\n", "feat: initial app", "2026-12-08")
            self._commit_file(
                root,
                "CODE_HEALTH.md",
                "\n".join(
                    [
                        "# 代码体检台账",
                        "",
                        "## 已豁免 / 暂不动清单",
                        "- `legacy.py`：2026-12-31 前暂不动",
                        "",
                        "## 历次记录",
                        "- **2026-12-10** | `整体健康` | 落地：无 | 延后：无",
                    ]
                )
                + "\n",
                "docs: record baseline ledger",
                "2026-12-10",
            )
            self._commit_file(root, "src/app.py", "X = 2\n", "feat: same day tweak", "2026-12-10")
            self._commit_file(root, "src/app.py", "X = 3\n", "feat: next day change", "2026-12-11")
            self._commit_file(root, "README.md", "# Demo\n", "docs: add readme", "2026-12-12")

            out_no_health = self._run_scan(root)
            self.assertIn(
                "上次体检记录 (台账 CODE_HEALTH.md): 2026-12-10（暂无 health 提交）",
                out_no_health,
            )
            self.assertIn("其后新增业务提交: 1 次 (总提交 2 次)", out_no_health)
            self.assertIn("[冷却期提示] 距上次体检仅新增 1 次业务提交", out_no_health)
            self.assertNotIn("[冷却期预警]", out_no_health)

            # Case 2: Ledger date is newer than the latest (health) commit
            self._commit_file(root, "src/app.py", "X = 4\n", "fix(health): cleanup", "2026-12-13")
            self._commit_file(root, "src/app.py", "X = 5\n", "feat: pre-ledger prod", "2026-12-14")
            self._commit_file(
                root,
                "CODE_HEALTH.md",
                "\n".join(
                    [
                        "# 代码体检台账",
                        "",
                        "## 历次记录",
                        "- **2026-12-15** | `增量健康` | 落地：无 | 延后：无",
                        "- **2026-12-10** | `整体健康` | 落地：无 | 延后：无",
                    ]
                )
                + "\n",
                "docs: update ledger without health tag",
                "2026-12-15",
            )
            self._commit_file(root, "src/app.py", "X = 6\n", "feat: post-ledger 1", "2026-12-16")
            self._commit_file(root, "src/app.py", "X = 7\n", "feat: post-ledger 2", "2026-12-17")

            out_newer_ledger = self._run_scan(root)
            self.assertIn(
                "上次体检记录 (台账 CODE_HEALTH.md): 2026-12-15（晚于最近 health 提交 2026-12-13",
                out_newer_ledger,
            )
            self.assertIn("其后新增业务提交: 2 次 (总提交 2 次)", out_newer_ledger)
            self.assertIn("[冷却期提示] 距上次体检仅新增 2 次业务提交", out_newer_ledger)

            # Reaching COOLDOWN_PROD_COMMITS after ledger date clears cooldown prompt
            for offset, day in enumerate(("2026-12-18", "2026-12-19", "2026-12-20"), start=3):
                self._commit_file(
                    root, "src/app.py", f"X = {5 + offset}\n", f"feat: post-ledger {offset}", day
                )
            out_cleared = self._run_scan(root)
            self.assertIn(f"其后新增业务提交: {scan.COOLDOWN_PROD_COMMITS} 次", out_cleared)
            self.assertNotIn("[冷却期提示]", out_cleared)
            self.assertNotIn("[冷却期预警]", out_cleared)

    def test_find_empty_dirs_ignores_symlink_and_skipped_subdirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src/real_empty").mkdir(parents=True)
            (root / "src/ds_only").mkdir(parents=True)
            (root / "src/ds_only/.DS_Store").write_bytes(b"junk")

            (root / "src/only_skipped/node_modules").mkdir(parents=True)
            (root / "external_target").mkdir(parents=True)
            (root / "src/only_symlink").mkdir(parents=True)
            os.symlink(root / "external_target", root / "src/only_symlink/linked")

            empty_dirs = scan._find_empty_dirs(str(root))
            self.assertEqual(sorted(empty_dirs), ["src/ds_only", "src/real_empty"])

    def test_forbidden_path_guard_blocks_direct_and_symlink_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            fake_forbidden = base / "restricted_cloud"
            fake_forbidden.mkdir()
            symlink_entry = base / "link_to_cloud"
            os.symlink(fake_forbidden, symlink_entry)

            orig_forbidden = scan.ICLOUD_FORBIDDEN
            orig_argv = sys.argv
            try:
                scan.ICLOUD_FORBIDDEN = str(fake_forbidden)
                for target in (str(fake_forbidden), str(symlink_entry)):
                    sys.argv = ["scan.py", target]
                    err_buf = io.StringIO()
                    with redirect_stderr(err_buf):
                        rc = scan.main()
                    self.assertEqual(rc, 2)
                    self.assertIn("restricted directory", err_buf.getvalue())
            finally:
                scan.ICLOUD_FORBIDDEN = orig_forbidden
                sys.argv = orig_argv

    def test_monorepo_subdir_strips_git_prefix_and_handles_empty_git_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty_repo = Path(tmp) / "empty_repo"
            empty_repo.mkdir()
            self._git(empty_repo, "init")
            out_empty = self._run_scan(empty_repo)
            self.assertIn("Git 仓库暂无提交记录。", out_empty)

            mono = Path(tmp) / "monorepo"
            mono.mkdir()
            self._git(mono, "init")
            self._commit_file(mono, "packages/other/a.py", "A = 1\n", "feat: other pkg", "2026-12-10")
            self._commit_file(mono, "packages/web/app.py", "X = 1\n", "feat: web v1", "2026-12-12")
            # Intentionally older author date on newer commit to verify min..max span.
            self._commit_file(mono, "packages/web/app.py", "X = 2\n", "fix: web v2", "2026-12-09")

            out_sub = self._run_scan(mono / "packages/web")
            self.assertIn("提交总数 (不含 merge): 2 | 时间跨度: 2026-12-09 .. 2026-12-12", out_sub)
            self.assertIn("2x  app.py", out_sub)
            self.assertNotIn("packages/other/a.py", out_sub)


if __name__ == "__main__":
    unittest.main()
