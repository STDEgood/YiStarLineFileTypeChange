/**
 * 示例：C 语言版的任务清单，用来试试「C -> 其他语言」的结构骨架转换。
 */
#include <stdio.h>

typedef struct {
    char title[64];
    int done;
} Task;

int count_pending(Task *tasks, int n) {
    int total = 0;
    for (int i = 0; i < n; i++) {
        if (!tasks[i].done) {
            total++;
        }
    }
    return total;
}

void print_task(Task task) {
    printf("[%s] %s\n", task.done ? "x" : " ", task.title);
}

int main(void) {
    Task tasks[2] = {{"写文档", 1}, {"做转换", 0}};
    print_task(tasks[0]);
    return count_pending(tasks, 2);
}
