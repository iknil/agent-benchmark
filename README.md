# agent-benchmark

本地运行的 Agent 评测工具。使用经过脱敏的编程、技术文档和自动化任务，对比
Codex、Antigravity、DeepSeek Harness 等组合。Mock 适配器可离线检查评测流程。

## 快速开始

```sh
uv sync
uv run agent-bench doctor
uv run agent-bench tasks list
uv run agent-bench privacy scan --strict
uv run agent-bench run --targets configs/targets.example.yaml --target mock-smoke
```

Mock 默认回显提示词，用于验证试验执行和报告生成，样例任务的评分通常会失败。
运行真实 Agent 前，先完成对应 CLI 的认证，并按需编辑本地配置。

```sh
cp configs/targets.example.yaml configs/targets.local.yaml
uv run agent-bench run --targets configs/targets.local.yaml --target codex-default --dry-run
uv run agent-bench run --targets configs/targets.local.yaml --target codex-default --trials 2 --concurrency 2
```

未指定 `--target` 时选择全部已启用的目标。可用 `--task` 或 `--category` 缩小范围。
每次运行输出实际报告路径。人工评分时，按报告提示填写
`rubric_*_manual.yaml` 的每项分数，再运行以下命令。也可通过 `--judge-target`
选择自动评分目标。

```sh
uv run agent-bench grade "$RUN_DIR"
uv run agent-bench report "$RUN_DIR"
uv run agent-bench report "$RUN_DIR" --format json
```

先将 `privacy/redaction.example.yaml` 复制为 `privacy/redaction.local.yaml`
并填入本地替换表，然后脱敏及检查待发布的任务。

```sh
uv run agent-bench privacy redact --input drafts/my-task --output tasks/coding/my-task
uv run agent-bench privacy scan --strict
uv run pytest
```

## 目录和隐私

- `tasks/` 保存公开任务、`fixture/` 和隐藏验证脚本 `verify/`。试验只复制 fixture。
- `configs/` 保存示例目标，`privacy/` 保存扫描规则和替换表示例。
- `runs/` 保存评测清单、响应、差异、评分和报告。
- 原始任务留在 `drafts/`。本地认证配置、真实替换表和运行产物不可提交。
- 公开任务和测试只使用合成数据，例如 `example.test` 和 `192.0.2.10`。
  提交前检查真实姓名、内部主机名、凭据和个人路径是否已移除。
