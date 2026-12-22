#!/usr/bin/env python3
"""PyInstaller 打包小狗搜索。"""
import subprocess, sys
cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile",
       "--windowed", "--name", "puppy-search", "--collect-all", "searchcore",
       "puppy_search.py"]
print("Running:", " ".join(cmd))
raise SystemExit(subprocess.call(cmd))
