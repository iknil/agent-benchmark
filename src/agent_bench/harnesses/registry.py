"""Resolve an adapter by its configured name."""

from agent_bench.harnesses.antigravity import AntigravityAdapter
from agent_bench.harnesses.base import HarnessAdapter
from agent_bench.harnesses.codex import CodexAdapter
from agent_bench.harnesses.dsh import DshAdapter
from agent_bench.harnesses.mock import MockAdapter

ADAPTERS: dict[str, type[HarnessAdapter]] = {
    adapter.name: adapter
    for adapter in (CodexAdapter, AntigravityAdapter, DshAdapter, MockAdapter)
}


def get_adapter(name: str) -> HarnessAdapter:
    try:
        adapter = ADAPTERS[name]
    except KeyError as exc:
        raise ValueError(f"Unknown harness: {name}") from exc
    return adapter()
