#!/usr/bin/env python3
"""小狗搜索入口：无参数开 GUI，有参数走 CLI。"""
import sys
from searchcore.cli import main

if __name__ == "__main__":
    if len(sys.argv) == 1:
        sys.argv.append("gui")
    raise SystemExit(main())
