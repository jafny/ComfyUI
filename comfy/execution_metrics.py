"""Execution metrics tracking for ComfyUI 2.0.

Tracks per-node and per-prompt execution statistics including timing,
memory usage, and error rates. Accessible via the /api/v2/metrics endpoint.
"""

import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field


@dataclass
class NodeExecutionRecord:
    """Record of a single node execution."""
    node_id: str
    class_type: str
    start_time: float
    end_time: float = 0.0
    success: bool = True
    error_message: str = ""

    @property
    def duration(self) -> float:
        if self.end_time == 0.0:
            return time.monotonic() - self.start_time
        return self.end_time - self.start_time


@dataclass
class PromptExecutionRecord:
    """Record of a full prompt execution."""
    prompt_id: str
    start_time: float
    end_time: float = 0.0
    success: bool = True
    node_count: int = 0
    nodes_executed: int = 0
    nodes_cached: int = 0
    error_node_id: str = ""
    error_message: str = ""
    node_records: list = field(default_factory=list)

    @property
    def duration(self) -> float:
        if self.end_time == 0.0:
            return time.monotonic() - self.start_time
        return self.end_time - self.start_time


class ExecutionMetrics:
    """Thread-safe execution metrics collector."""

    def __init__(self, max_history: int = 100):
        self._lock = threading.Lock()
        self._max_history = max_history
        self._prompt_history: list[PromptExecutionRecord] = []
        self._current_prompt: PromptExecutionRecord | None = None
        self._current_node: NodeExecutionRecord | None = None

        # Aggregate stats
        self._total_prompts = 0
        self._total_successful = 0
        self._total_failed = 0
        self._total_execution_time = 0.0
        self._node_type_stats: dict[str, dict] = defaultdict(
            lambda: {"count": 0, "total_time": 0.0, "errors": 0}
        )

    def start_prompt(self, prompt_id: str, node_count: int = 0):
        """Called when a prompt starts executing."""
        with self._lock:
            self._current_prompt = PromptExecutionRecord(
                prompt_id=prompt_id,
                start_time=time.monotonic(),
                node_count=node_count,
            )

    def start_node(self, node_id: str, class_type: str):
        """Called when a node starts executing."""
        with self._lock:
            self._current_node = NodeExecutionRecord(
                node_id=node_id,
                class_type=class_type,
                start_time=time.monotonic(),
            )

    def finish_node(self, node_id: str, success: bool = True, error_message: str = "", cached: bool = False):
        """Called when a node finishes executing."""
        with self._lock:
            if self._current_prompt is not None:
                if cached:
                    self._current_prompt.nodes_cached += 1
                else:
                    self._current_prompt.nodes_executed += 1

            if self._current_node is not None and self._current_node.node_id == node_id:
                self._current_node.end_time = time.monotonic()
                self._current_node.success = success
                self._current_node.error_message = error_message

                # Update node type stats
                class_type = self._current_node.class_type
                stats = self._node_type_stats[class_type]
                stats["count"] += 1
                stats["total_time"] += self._current_node.duration
                if not success:
                    stats["errors"] += 1

                if self._current_prompt is not None:
                    self._current_prompt.node_records.append(self._current_node)

                self._current_node = None

    def finish_prompt(self, prompt_id: str, success: bool = True, error_node_id: str = "", error_message: str = ""):
        """Called when a prompt finishes executing."""
        with self._lock:
            if self._current_prompt is not None and self._current_prompt.prompt_id == prompt_id:
                self._current_prompt.end_time = time.monotonic()
                self._current_prompt.success = success
                self._current_prompt.error_node_id = error_node_id
                self._current_prompt.error_message = error_message

                self._total_prompts += 1
                self._total_execution_time += self._current_prompt.duration
                if success:
                    self._total_successful += 1
                else:
                    self._total_failed += 1

                self._prompt_history.append(self._current_prompt)
                if len(self._prompt_history) > self._max_history:
                    self._prompt_history.pop(0)

                self._current_prompt = None

    def get_summary(self) -> dict:
        """Get a summary of execution metrics."""
        with self._lock:
            avg_time = (
                self._total_execution_time / self._total_prompts
                if self._total_prompts > 0
                else 0.0
            )

            # Top 10 slowest node types
            slowest_nodes = sorted(
                [
                    {
                        "class_type": k,
                        "avg_time": v["total_time"] / v["count"] if v["count"] > 0 else 0,
                        "total_executions": v["count"],
                        "error_rate": v["errors"] / v["count"] if v["count"] > 0 else 0,
                    }
                    for k, v in self._node_type_stats.items()
                ],
                key=lambda x: x["avg_time"],
                reverse=True,
            )[:10]

            # Recent prompt history (last 20)
            recent = []
            for p in self._prompt_history[-20:]:
                recent.append({
                    "prompt_id": p.prompt_id,
                    "duration": round(p.duration, 3),
                    "success": p.success,
                    "nodes_executed": p.nodes_executed,
                    "nodes_cached": p.nodes_cached,
                    "error_message": p.error_message if not p.success else "",
                })

            return {
                "totals": {
                    "prompts_executed": self._total_prompts,
                    "successful": self._total_successful,
                    "failed": self._total_failed,
                    "total_execution_time": round(self._total_execution_time, 3),
                    "average_execution_time": round(avg_time, 3),
                },
                "slowest_node_types": slowest_nodes,
                "recent_prompts": recent,
                "currently_executing": {
                    "prompt_id": self._current_prompt.prompt_id if self._current_prompt else None,
                    "elapsed": round(self._current_prompt.duration, 3) if self._current_prompt else None,
                    "current_node": self._current_node.class_type if self._current_node else None,
                },
            }


# Global metrics instance
metrics = ExecutionMetrics()
