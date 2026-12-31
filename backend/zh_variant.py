"""Simplified vs Traditional Chinese — from evidence only.

Measured (2026-12-13, Tesseract 5 tessdata_best): the Traditional model writes
TRADITIONAL characters even when the page is Simplified (and the reverse,
less accurately), and its word confidence is higher on both. So neither OCR
output nor confidence can tell the two scripts apart. Real evidence is used
instead, and nothing is guessed when there is none (pictures: chinese_script):

1. a language tag (ComicInfo LanguageISO, EPUB dc:language, PDF /Lang):
   zh-Hant / zh-TW / zh-HK / zh-MO -> Traditional; zh-Hans / zh-CN / zh-SG -> Simplified;
2. real text (EPUB/PDF text layer, pasted text): characters that exist in only
   one of the two scripts (a fixed table of common pairs below).
"""
from __future__ import annotations

import re
from typing import Any

# Common characters that differ between the scripts: simplified, traditional.
_PAIRS = (
    "们們 这這 说說 来來 时時 个個 国國 会會 么麼 为為 对對 发發 没沒 还還 过過 后後 里裡 样樣 见見 开開 门門 "
    "东東 长長 头頭 话話 让讓 谁誰 问問 吗嗎 听聽 应應 当當 经經 动動 现現 学學 爱愛 车車 马馬 鸟鳥 龙龍 气氣 "
    "杀殺 战戰 师師 剑劍 无無 从從 给給 们們 实實 点點 关關 机機 们們 两兩 难難 边邊 体體 书書 却卻 将將 声聲 "
    "处處 觉覺 总總 认認 识識 该該 帮幫 别別 刚剛 线線 级級 结結 绝絕 继繼 续續 红紅 终終 买買 卖賣 钱錢 "
    "铁鐵 银銀 错錯 间間 闻聞 阵陣 阳陽 阴陰 际際 随隨 险險 风風 飞飛 饭飯 馆館 鱼魚 鸡雞 黄黃 齐齊 龟龜 "
    "灵靈 魂魂 梦夢 宝寶 尽盡 层層 岁歲 岛島 帅帥 广廣 庆慶 张張 强強 归歸 录錄 忆憶 怀懷 态態 恶惡 "
    "惊驚 惯慣 战戰 担擔 护護 报報 拥擁 择擇 挡擋 换換 损損 摆擺 敌敵 数數 斗鬥 时時 显顯 术術 杂雜 权權 "
    "条條 来來 杨楊 极極 树樹 标標 样樣 桥橋 梦夢 检檢 欢歡 毕畢 汉漢 汤湯 沟溝 济濟 浅淺 测測 浑渾 "
    "满滿 灭滅 灯燈 烟煙 热熱 爷爺 牵牽 犹猶 狱獄 独獨 猎獵 环環 现現 电電 画畫 疗療 皱皺 盖蓋 监監 "
    "盘盤 着著 矿礦 码碼 础礎 确確 礼禮 祸禍 种種 称稱 积積 穷窮 窃竊 竞競 笔筆 简簡 粮糧 紧緊 纪紀 "
    "约約 纸紙 练練 组組 细細 织織 经經 绍紹 绕繞 绘繪 给給 统統 绿綠 网網 罗羅 职職 联聯 肃肅 脑腦 "
    "脸臉 节節 艺藝 药藥 获獲 虽雖 蛇蛇 衅釁 补補 装裝 规規 视視 览覽 计計 订訂 讨討 让讓 训訓 记記 "
    "讲講 许許 论論 设設 访訪 证證 评評 识識 诉訴 词詞 试試 诗詩 诚誠 语語 误誤 请請 读讀 课課 谈談 "
    "谢謝 象象 贝貝 负負 贡貢 财財 责責 败敗 货貨 质質 贵貴 费費 贺賀 资資 赏賞 赛賽 赶趕 赵趙 跃躍 "
    "践踐 车車 转轉 轮輪 软軟 轻輕 载載 较較 辈輩 边邊 达達 迁遷 运運 近近 进進 远遠 违違 连連 迟遲 "
    "适適 选選 递遞 逻邏 遗遺 邮郵 邻鄰 酱醬 释釋 针針 钟鐘 钢鋼 钥鑰 锁鎖 镇鎮 镜鏡 门門 闪閃 闭閉 "
    "闹鬧 队隊 阶階 际際 陆陸 陈陳 隐隱 难難 雾霧 静靜 顶頂 项項 顺順 须須 顾顧 预預 领領 题題 颜顏 "
    "风風 饮飲 饱飽 饿餓 驾駕 验驗 骑騎 骗騙 鲜鮮 鸣鳴 麦麥 黑黑"
)
_SIMP: set[str] = set()
_TRAD: set[str] = set()
for _p in _PAIRS.split():
    if len(_p) == 2 and _p[0] != _p[1]:
        _SIMP.add(_p[0])
        _TRAD.add(_p[1])
_BOTH = _SIMP & _TRAD  # a character that is simplified in one pair and traditional in another
_SIMP -= _BOTH
_TRAD -= _BOTH

_TRAD_TAG = re.compile(r"^zh[-_](hant|tw|hk|mo)\b", re.I)
_SIMP_TAG = re.compile(r"^zh[-_](hans|cn|sg|my)\b", re.I)
OCR_LANG = {"simplified": "chi_sim", "traditional": "chi_tra"}
LABEL = {"simplified": "Simplified Chinese", "traditional": "Traditional Chinese"}


def from_tag(tag: str | None) -> str | None:
    t = (tag or "").strip()
    if _TRAD_TAG.match(t):
        return "traditional"
    if _SIMP_TAG.match(t):
        return "simplified"
    return None


def from_text(text: str | None, min_chars: int = 4) -> dict[str, Any]:
    """Count script-only characters in real text. A verdict needs at least
    ``min_chars`` of them and a 4:1 majority; otherwise variant is None."""
    s = t = 0
    for ch in (text or "")[:200000]:
        if ch in _SIMP:
            s += 1
        elif ch in _TRAD:
            t += 1
    variant = None
    if s + t >= min_chars:
        if s >= 4 * t:
            variant = "simplified"
        elif t >= 4 * s:
            variant = "traditional"
    return {"variant": variant, "simplified_only": s, "traditional_only": t}


def detect(tag: str | None = None, text: str | None = None) -> dict[str, Any] | None:
    """{variant, source, detail} or None when there is no evidence either way."""
    v = from_tag(tag)
    if v:
        return {"variant": v, "source": "language tag", "detail": f"language tag {tag!r}"}
    r = from_text(text)
    if r["variant"]:
        return {"variant": r["variant"], "source": "text",
                "detail": (f"{r['simplified_only']} Simplified-only and {r['traditional_only']} "
                           f"Traditional-only characters in the book's own text")}
    return None


def adjust_ocr_lang(lang: str, evidence: dict[str, Any] | None) -> tuple[str, str | None]:
    """When the requested OCR language asks for one Chinese script and the
    book has real evidence for the other, use the evidenced one (the wrong
    model loses ~40% of characters, measured). Anything else is unchanged."""
    if not evidence or evidence.get("variant") not in OCR_LANG:
        return lang, None
    want = OCR_LANG[evidence["variant"]]
    other = "chi_tra" if want == "chi_sim" else "chi_sim"
    tokens = lang.split("+")
    if other not in tokens or want in tokens:
        return lang, None
    new = "+".join(want if t == other else (want + "_vert" if t == other + "_vert" else t) for t in tokens)
    return new, (f"Read as {LABEL[evidence['variant']]} instead of {LABEL['simplified' if other == 'chi_sim' else 'traditional']}: "
                 f"{evidence.get('detail')}. Choose the OCR language in OCR Correction to override.")
