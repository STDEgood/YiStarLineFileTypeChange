// 示例：C++ 版的任务清单，用于演示「C++ -> 文档 / 其他语言」的转换。
#include <iostream>
#include <string>
#include <vector>

struct Task {
    std::string title;
    bool done = false;
};

class TaskBoard {
public:
    explicit TaskBoard(std::string name) : name_(std::move(name)) {}

    // 添加一条待办
    void add(const std::string &title) {
        tasks_.push_back(Task{title, false});
    }

    /* 统计未完成数量 */
    int countPending() const {
        int total = 0;
        for (const auto &task : tasks_) {
            if (!task.done) {
                total++;
            }
        }
        return total;
    }

private:
    std::string name_;
    std::vector<Task> tasks_;
};
