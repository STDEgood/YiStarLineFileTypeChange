"""示例脚本：用来演示「源码 -> 文档 / 另一种语言」的转换效果。"""

from __future__ import annotations

import json
from dataclasses import dataclass


@dataclass
class Task:
    """一条待办事项。"""

    title: str
    done: bool = False


class TaskBoard:
    """待办清单，支持添加、完成与导出。"""

    def __init__(self, name: str = "我的清单") -> None:
        self.name = name
        self.tasks: list[Task] = []

    def add(self, title: str) -> Task:
        """添加一条待办。"""
        task = Task(title)
        self.tasks.append(task)
        return task

    def finish(self, index: int) -> bool:
        """把第 index 条标记为完成。"""
        if 0 <= index < len(self.tasks):
            self.tasks[index].done = True
            return True
        return False

    def pending(self) -> list[Task]:
        return [task for task in self.tasks if not task.done]

    def to_json(self) -> str:
        payload = [
            {"title": task.title, "done": task.done}
            for task in self.tasks
        ]
        return json.dumps(payload, ensure_ascii=False, indent=2)


def main() -> None:
    board = TaskBoard("演示清单")
    board.add("把 Markdown 转成 PDF")
    board.add("把 CSV 转成 Excel")
    board.finish(0)
    print(board.to_json())


if __name__ == "__main__":
    main()
