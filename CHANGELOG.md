# 更新记录

## 2026-12-18 — 合并本机直连与 WB 网关当日 Token 用量

**执行 Agent**：未记录
**模型**：未记录
**进度**：5/5
**改了什么**：代码提交 `055975d` 接入工作台 `/api/kindle-summary?v=2` 新增的 `remote_usage` 与 `combined_usage` 白名单字段（`workbench.py` 解码校验、`renderer.py` 在 K3-B 左块展示「本机 + WB 网关」合计与分项并改用合并后的 Top 2 模型，旧摘要自动回退），同时包含工作台摘要瞬态超时保留新鲜缓存的既有本地改动；补齐 `test_workbench.py` 解码与渲染回归测试。
**验证**：`.venv/bin/pytest kindlehub -q` 共 237 项测试全部通过；实测 `:8799/api/kindle-summary?v=2` 返回合并数据（合计 8.44 亿 = 本机 6494.4 万 + WB 7.79 亿），`:8787/screen.png` HTTP 200 且 600×800 16 级灰度、右上 210px 避让区纯白。
**没做完**：无
**下一步**：无
**部署/发布**：代码已合入本地 `main`；公开镜像通过 `scripts/publish-to-github.sh` 同步推送至 `.release/` 远端 `main`；本机 `:8787` 服务已重启，`/health` 与 `/screen.png` 均返回 200，Kindle 设备下轮拉图自动刷新画面。

## 2026-11-28 — 联动工作台多引擎远端余额并加固校验与未知态渲染

**执行 Agent**：Antigravity
**模型**：gemini-pro-orchestrator-neon（实现与主控）；Codex gpt-6.2-sol（一二轮只读审查）；Claude Sonnet 5.5（三轮只读终审 PASS）
**进度**：5/5
**改了什么**：代码提交 `0ae6aed` 扩展 `workbench.py` v2 摘要白名单字段（`cache_pct`、`engines_count`、`remote_balance`/`accounts`/`updated_hhmm`/`realm`、`checkin_available`）并收紧 `_WIN_PATH` 防绕过正则（覆盖 `=` 与引号等前缀）；升级 `renderer.py` K3-B 副屏渲染多引擎远端余额，并在 `partial` 摘要服务/异常任务计数未知或 `projects` 缺失时改画「状态未知」与「项目脉搏」；同时为内置 `ey21` 补齐 `top_inset: 40` 并补充 `test_workbench.py` 回归测试。
**验证**：在 `main` 执行 `.venv/bin/pytest kindlehub -q` 共 235 项测试全部通过（含 `test_workbench.py` 21 passed）。
**没做完**：尚未执行 `git push` 及 `scripts/publish-to-github.sh` 同步公开 `.release/` 镜像（待确认）。
**下一步**：按需推送 `main` 并运行 `bash scripts/publish-to-github.sh` 同步公开镜像与发布版本。
**部署/发布**：代码与文档已提交至本地 `main`（尚未 `git push`）；`.release/` 公开镜像暂未同步；本机 `:8787` 服务已在本地重启生效（`/health` 返回 `ok`），Kindle 端脚本未改动。

## 2026-11-26 — 接入工作台 v2 契约与 K3-B 重墨双层框副屏

**执行 Agent**：Antigravity
**模型**：Orchestrator (Carbon)
**进度**：5/5
**改了什么**：代码提交 d04e4f8 接入本机工作台 `/api/kindle-summary?v=2` 白名单契约并实现 K3-B 黑条双层框重墨版全屏渲染（右上角 210px 留白避让系统栏、按激活屏幕按需采集并保留轻量积分池拼装），同时修复发布脚本扫描范围、`relay.conf` 暴露面、越狱直写模式 `kindle_seen` 遥测与 Antigravity T3 路径扫描。
**验证**：在 `main` 执行 `.venv/bin/pytest kindlehub -q` 共 234 项测试全部通过，本地隐私扫描零命中。
**没做完**：无
**下一步**：无
**部署/发布**：代码已合入本地 `main`；公开镜像通过 `scripts/publish-to-github.sh` 同步推送至 `.release/` 远端 `main`；本机 `:8787` 服务已在 `main` 重启生效并持续向 `relay` 推送 K3-B 帧（Kindle 端脚本仍为 `v1.13.1` 无需更新，设备下轮拉图自动刷新画面）。

## 2026-11-22 — 渲染 Workbench Kindle 摘要

**执行 Agent**：未记录
**模型**：未记录
**改了什么**：本地开发提交 3f690d2 增加 Workbench Kindle 摘要渲染；改动涉及 kindlehub/src/kindle_mcp_dashboard/workbench.py 和 kindlehub/tests/test_workbench.py。
**验证**：测试文件有对应改动；是否执行及结果未记录。
**没做完**：本地 .release/ 镜像 HEAD 仍是 2026-11-17 的 4f4f9cc；此后是否同步未见本地证据。
**下一步**：按 [CONTRIBUTING-AGENTS](CONTRIBUTING-AGENTS.md) 核对测试、隐私扫描与镜像同步，并分别记录结果。
**部署/发布**：开发仓库提交于 11-22；本地发布镜像及 Kindle 实机均未见此改动的部署证据，远端最新状态未刷新核对。
