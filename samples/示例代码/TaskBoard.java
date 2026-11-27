/**
 * 示例：Java 版的任务清单，可以和 hello.c / Program.cs 互相转结构骨架。
 */
public class TaskBoard {

    /** 一条待办 */
    public static class Task {
        public String title;
        public boolean done;

        public Task(String title, boolean done) {
            this.title = title;
            this.done = done;
        }
    }

    // 统计未完成数量
    public int countPending(Task[] tasks) {
        int total = 0;
        for (Task task : tasks) {
            if (!task.done) {
                total++;
            }
        }
        return total;
    }

    /** 打印一条待办 */
    public void printTask(Task task) {
        System.out.println("[" + (task.done ? "x" : " ") + "] " + task.title);
    }
}
