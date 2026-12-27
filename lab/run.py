"""旧命令兼容入口。新实验使用 python -m evals.run matrix。"""

from evals.matrix import atomic, main, schedule, trial, variants


if __name__ == "__main__":
    main()
