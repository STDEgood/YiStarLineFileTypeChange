// 示例：C# 版的任务清单，用于演示「C# -> 文档 / 其他语言」的转换。
using System;
using System.Collections.Generic;

namespace Demo
{
    /// <summary>一条待办</summary>
    public class Task
    {
        public string Title { get; set; }
        public bool Done { get; set; }

        public Task(string title, bool done = false)
        {
            Title = title;
            Done = done;
        }
    }

    public class TaskBoard
    {
        private readonly List<Task> _tasks = new List<Task>();

        // 添加一条待办
        public void Add(string title)
        {
            _tasks.Add(new Task(title));
        }

        /// <summary>统计未完成数量</summary>
        public int CountPending()
        {
            int total = 0;
            foreach (var task in _tasks)
            {
                if (!task.Done)
                {
                    total++;
                }
            }
            return total;
        }
    }
}
