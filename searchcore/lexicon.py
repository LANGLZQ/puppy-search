"""内置词表（零依赖）：中文词典最大匹配 + 停用词 + 离线英汉小词典。

诚实说明：词表是手工精选的常用词（数百词），远不及 jieba 的大词典；
作用是让常见词组（搜索引擎/机器学习…）成为完整 token、查询时去掉
虚词，比纯单字+双字组更精准。未登录词仍靠双字组召回，不会漏检。
"""

# 常用中文词（科技/生活/通用），最大匹配用；长词优先
ZH_WORDS = set("""
搜索引擎 机器学习 深度学习 人工智能 自然语言 神经网络 大数据 云计算 区块链
物联网 操作系统 数据库 编程语言 软件开发 开源软件 爬虫 索引 排序 算法
数据结构 计算机 互联网 网站 网页 浏览器 服务器 客户端 前端 后端 全栈
框架 接口 协议 安全 加密 密码 隐私 广告 竞价 排名 权重 聚类 去重
分词 词典 停用词 向量 语义 检索 查询 关键词 标题 正文 摘要 快照
种子 站点 域名 链接 页面 文档 文件 文件夹 下载 上传 压缩 解压
视频 音频 图片 音乐 电影 新闻 博客 社区 论坛 问答 百科 知识
教程 入门 高级 性能 优化 测试 部署 发布 版本 更新 升级 安装
配置 设置 用户 账号 登录 注册 收藏 历史 热搜 推荐 相关 相似
天气 翻译 词典 计算器 单位 换算 时间 日期 星期 今天 明天 昨天
中国 北京 上海 广州 深圳 杭州 成都 武汉 西安 南京 天津 重庆
大学 学校 学生 老师 教育 学习 考试 课程 书籍 阅读 写作
工作 生活 健康 医疗 医院 运动 健身 饮食 菜谱 美食 旅行 酒店
机票 火车 汽车 手机 电脑 笔记本 平板 耳机 相机 电池 屏幕
价格 购物 商店 优惠 支付 银行 金融 股票 投资 经济 市场 公司
产品 设计 开发 运营 产品经理 程序员 工程师 创业 团队 项目
管理 效率 办公 文档 表格 演示 会议 邮件 日历 提醒 任务
小狗 猫咪 宠物 动物 植物 花草 自然 环境 天气预报 空气 质量
科学 技术 工程 数学 物理 化学 生物 地理 历史 文化 艺术
语言 汉语 英语 中文 英文 日语 韩语 法语 德语 俄语
方法 问题 答案 原因 结果 影响 发展 历史 现状 未来 趋势
如何 怎么 什么 为什么 哪里 哪个 多少 什么时候 可以 需要 应该
介绍 说明 指南 手册 官方 文档中心 帮助中心 常见问题
红烧肉 家常菜 菜谱做法 初学者 编程入门 搜索引擎原理
自动喂种子 定时重爬 本地文件 即时答案 高级语法 搜索建议
站点权重 域名质量 结果聚类 语义搜索 混合检索 离线翻译
""".split())

STOPWORDS_CN = set("的 了 是 在 和 与 或 及 也 都 就 还 又 很 更 最 不 没 有 为 以 于 "
                   "之 其 这 那 我 你 他 她 它 我们 你们 他们 一个 一些 什么 怎么 "
                   "吗 呢 吧 啊 嗯 哦 被 把 让 从 到 对 向 给 跟 比 等 中 上 下 里 "
                   "而 但 若 则 因 所 以 已经 正在 可以 能够 需要 应该 会 能 要 想".split())
STOPWORDS_EN = set("the a an and or of to in is are was were be been being for on "
                   "with as at by from it its this that these those i you he she "
                   "we they my your his her our their me him us them what how why "
                   "when where which who whom can could should would do does did "
                   "have has had not no yes if then than so such into about over "
                   "under more most other some any only own same too very just".split())

# 离线英汉小词典（常用词；查不到就老实说查不到，不联网、不编造）
EN_ZH = {
    "dog": "狗", "cat": "猫", "search": "搜索", "engine": "引擎；发动机",
    "computer": "计算机", "program": "程序", "software": "软件", "hardware": "硬件",
    "internet": "互联网", "website": "网站", "web": "网络；网页", "page": "页面；页",
    "file": "文件", "folder": "文件夹", "download": "下载", "upload": "上传",
    "user": "用户", "password": "密码", "login": "登录", "account": "账号；账户",
    "book": "书", "school": "学校", "student": "学生", "teacher": "老师",
    "learn": "学习", "study": "学习；研究", "language": "语言", "chinese": "中文；中国的",
    "english": "英语；英文", "translate": "翻译", "translation": "翻译",
    "weather": "天气", "today": "今天", "tomorrow": "明天", "yesterday": "昨天",
    "time": "时间", "date": "日期", "day": "天；日", "week": "周；星期",
    "month": "月", "year": "年", "morning": "早上", "evening": "晚上", "night": "夜晚",
    "hello": "你好", "thanks": "谢谢", "thank": "感谢", "please": "请",
    "good": "好", "bad": "坏；差", "big": "大", "small": "小", "fast": "快",
    "slow": "慢", "new": "新", "old": "旧；老", "hot": "热；热门", "cold": "冷",
    "water": "水", "food": "食物", "eat": "吃", "drink": "喝", "home": "家",
    "house": "房子", "city": "城市", "country": "国家", "world": "世界",
    "people": "人们", "friend": "朋友", "family": "家庭", "child": "孩子",
    "work": "工作", "job": "工作；职业", "money": "钱", "price": "价格",
    "buy": "买", "sell": "卖", "shop": "商店；购物", "market": "市场",
    "music": "音乐", "video": "视频", "image": "图片；图像", "photo": "照片",
    "news": "新闻", "blog": "博客", "video": "视频", "game": "游戏",
    "phone": "电话；手机", "email": "电子邮件", "message": "消息",
    "data": "数据", "database": "数据库", "server": "服务器", "code": "代码",
    "python": "Python（编程语言）；蟒蛇", "java": "Java（编程语言）；咖啡",
    "open": "打开；开放", "close": "关闭", "free": "免费；自由", "safe": "安全",
    "privacy": "隐私", "security": "安全", "index": "索引", "crawler": "爬虫",
    "result": "结果", "query": "查询", "keyword": "关键词", "title": "标题",
    "content": "内容", "text": "文本", "link": "链接", "site": "站点；网站",
    "health": "健康", "travel": "旅行", "hotel": "酒店", "train": "火车；训练",
    "car": "汽车", "road": "路", "map": "地图", "question": "问题", "answer": "答案",
    "help": "帮助", "guide": "指南", "tutorial": "教程", "example": "例子",
    "version": "版本", "update": "更新", "install": "安装", "settings": "设置",
    "history": "历史；记录", "favorite": "收藏；最喜欢的", "hot": "热；热门",
    "puppy": "小狗", "happy": "开心；快乐", "love": "爱；喜欢", "like": "喜欢；像",
    "make": "做；制作", "build": "构建；建造", "create": "创建", "delete": "删除",
    "add": "添加", "remove": "移除；删除", "find": "查找；找到", "get": "得到；获取",
    "set": "设置；集合", "list": "列表", "sort": "排序", "filter": "过滤；筛选",
    "cluster": "聚类；簇", "weight": "权重；重量", "quality": "质量",
    "semantic": "语义的", "vector": "向量", "similar": "相似的", "related": "相关的",
}
ZH_EN = {}
for _en, _zh in EN_ZH.items():
    for _part in _zh.replace("（编程语言）", "").split("；"):
        _part = _part.strip()
        if _part and _part not in ZH_EN and len(_part) <= 4:
            ZH_EN[_part] = _en
ZH_EN.update({"小狗": "puppy", "搜索引擎": "search engine", "机器学习": "machine learning",
              "人工智能": "artificial intelligence", "谢谢": "thank you",
              "你好": "hello", "再见": "goodbye", "早上好": "good morning",
              "晚安": "good night", "对不起": "sorry", "没关系": "never mind"})
