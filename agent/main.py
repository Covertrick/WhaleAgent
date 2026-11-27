from .config import MODEL_NAME
from .core.coding_executor import CodingExecutorAdapter
from .core.loop import agent_loop
from .hooks import trigger_hook
from .memory import build_system
from .orchestrator import Orchestrator


def _legacy_turn(history: list[dict], query: str, executor: CodingExecutorAdapter) -> str:
    history.append({"role": "user", "content": query})
    agent_loop(history, active_request=query, executor=executor, trace_channel="cli")
    final = history[-1]
    if final.get("role") == "assistant" and final.get("content"):
        return str(final["content"])
    return ""


def main() -> None:
    """交互式 CLI。

    默认走旧路径（已冻结的行为）；加 ``--orchestrator`` 走统一 Agent Loop。
    两条路径共用同一套工具与执行口，便于对照输出是否一致。
    """
    import sys

    use_orchestrator = "--orchestrator" in sys.argv
    print(f"Agent正在运行，模型: {MODEL_NAME}")
    print(f"路径: {'orchestrator' if use_orchestrator else 'legacy'}")
    print("输入任务，回车发送，输入 exit 退出。\n")

    executor = CodingExecutorAdapter()
    legacy_history: list[dict] = [{"role": "system", "content": build_system()}]
    orchestrator = Orchestrator() if use_orchestrator else None
    task_id = "cli:main"
    orch_history: list[dict] = []

    while True:
        try:
            query = input("\033[36ms01 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.lower() in ("exit", ""):
            break

        trigger_hook("UserPromptSubmit", query)
        if orchestrator is not None:
            outcome = orchestrator.run_turn(
                task_id=task_id,
                text=query,
                history=orch_history,
                executor=executor,
                channel="cli",
            )
            print(outcome.reply)
            print(
                f"\033[90m[state] v{outcome.state_version} "
                f"trace={outcome.trace_id} success={outcome.success}\033[0m"
            )
        else:
            print(_legacy_turn(legacy_history, query, executor))
        print()


if __name__ == "__main__":
    main()
