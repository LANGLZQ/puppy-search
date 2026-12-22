"""内置种子站点清单（自动喂种子用）+ 系统计划任务命令生成。

学 YaCy：种子/起始 URL 清单 + 调度器定时重爬保鲜；
学 Marginalia：人工精选、文本型小站优先，不贪大站；
学 SearXNG：来源按分类组织、可逐个启用/禁用。
清单只放公开站点；爬取时仍逐站遵守 robots.txt 并限速，
robots 禁止的页面会被跳过（不会绕过）。
"""

# (分类, 名称, URL, 说明)
BUILTIN_SEEDS = [
    # 百科 / 知识
    ("百科", "中文维基百科", "https://zh.wikipedia.org/wiki/Wikipedia:首页", "开放百科"),
    ("百科", "英文维基百科", "https://en.wikipedia.org/wiki/Main_Page", "开放百科"),
    ("百科", "维基文库", "https://zh.wikisource.org/wiki/Main_Page", "开放文本库"),
    ("百科", "Project Gutenberg", "https://www.gutenberg.org/", "公版电子书"),
    ("百科", "Internet Archive", "https://archive.org/", "开放存档"),
    # 开发 / 文档
    ("开发", "Python 中文文档", "https://docs.python.org/zh-cn/3/", "官方文档"),
    ("开发", "MDN 中文", "https://developer.mozilla.org/zh-CN/", "Web 文档"),
    ("开发", "Microsoft Learn 中文", "https://learn.microsoft.com/zh-cn/", "官方文档"),
    ("开发", "Git 中文书", "https://git-scm.com/book/zh/v2", "Pro Git 中文版"),
    ("开发", "Rust 文档", "https://doc.rust-lang.org/book/", "官方教程"),
    ("开发", "Go 文档", "https://go.dev/doc/", "官方文档"),
    ("开发", "Node.js 中文", "https://nodejs.org/zh-cn", "官方站"),
    ("开发", "阮一峰的网络日志", "https://www.ruanyifeng.com/blog/", "中文技术博客"),
    ("开发", "酷壳 CoolShell", "https://coolshell.cn/", "中文技术博客"),
    # 开源 / 社区
    ("开源", "GitHub Trending", "https://github.com/trending", "热门仓库"),
    ("开源", "GitLab Explore", "https://gitlab.com/explore", "开源项目"),
    ("开源", "Gitee 推荐", "https://gitee.com/explore", "国内开源"),
    ("开源", "OSCHINA", "https://www.oschina.net/", "开源社区"),
    ("开源", "Hacker News", "https://news.ycombinator.com/", "技术社区"),
    ("开源", "V2EX", "https://www.v2ex.com/", "中文社区"),
    # 科技新闻
    ("科技", "IT之家", "https://www.ithome.com/", "科技资讯"),
    ("科技", "36氪", "https://36kr.com/", "科技资讯"),
    ("科技", "少数派", "https://sspai.com/", "效率/科技"),
    ("科技", "Solidot", "https://www.solidot.org/", "科技资讯"),
    ("科技", "Ars Technica", "https://arstechnica.com/", "科技媒体"),
    ("科技", "The Verge", "https://www.theverge.com/", "科技媒体"),
    # 中文博客 / 社区
    ("博客", "博客园", "https://www.cnblogs.com/", "中文技术博客"),
    ("博客", "掘金", "https://juejin.cn/", "中文技术社区"),
    ("博客", "SegmentFault", "https://segmentfault.com/", "中文问答社区"),
    ("博客", "少数派 Matrix", "https://sspai.com/matrix", "用户投稿"),
    # 学术
    ("学术", "arXiv CS", "https://arxiv.org/list/cs/recent", "论文预印本"),
    ("学术", "Semantic Scholar", "https://www.semanticscholar.org/", "学术搜索"),
    ("学术", "NASA", "https://www.nasa.gov/", "航天科普"),
    # 生活 / 文化
    ("生活", "维基导游中文", "https://zh.wikivoyage.org/wiki/Main_Page", "旅行指南"),
    ("生活", "下厨房", "https://www.xiachufang.com/", "菜谱"),
    ("生活", "果壳", "https://www.guokr.com/", "科普社区"),
]

CATEGORIES = []
for _c, _n, _u, _d in BUILTIN_SEEDS:
    if _c not in CATEGORIES:
        CATEGORIES.append(_c)


def builtin_seed_dicts(categories=None):
    return [{"category": c, "name": n, "url": u, "note": d, "builtin": 1}
            for c, n, u, d in BUILTIN_SEEDS
            if not categories or c in categories]


def schedule_commands(python_exe="python", script="puppy_search.py",
                      interval_hours=24, db_path=None):
    """生成各平台系统计划任务命令（只生成文本，不自动执行，用户确认后自己跑）。"""
    db = f' --db "{db_path}"' if db_path else ""
    cmd = f'"{python_exe}" "{script}"{db} feed'
    hours = max(1, int(interval_hours))
    return {
        "windows": (f'schtasks /Create /TN "PuppySearchFeed" /SC HOURLY /MO {hours} '
                    f'/TR "{cmd}" /F'),
        "windows_delete": 'schtasks /Delete /TN "PuppySearchFeed" /F',
        "linux_crontab": f"0 */{hours} * * * {cmd} >> ~/.puppy-search/feed.log 2>&1",
        "macos_crontab": f"0 */{hours} * * * {cmd} >> ~/.puppy-search/feed.log 2>&1",
        "note": ("把对应命令复制到终端执行即可注册系统定时任务；"
                 "软件内调度（schedule --daemon / GUI 开关）只在软件运行时有效。"),
    }
