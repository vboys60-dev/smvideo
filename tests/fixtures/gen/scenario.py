"""合成課程的唯一資料來源：大綱、逐字稿與標準答案都從這裡推得。

時間一律是整數毫秒。修改本檔後要用 `make_all.py --update-expected` 更新
tests/fixtures/expected/*.json。
"""
from __future__ import annotations

import hashlib
import random
import unicodedata
from dataclasses import dataclass, field

from common import hms, srt_time

SEED = 20261221
DURATION_MS = 35 * 60 * 1000

COURSE_TITLE = "小法課程｜學習心智圖大綱"
COURSE_DATE_TEXT = "2026 年 12 月 21 日｜拜師座談"
COURSE_DATE_ISO = "2026-12-21"

CN_NUM = "零一二三四五六七八九十"


@dataclass(frozen=True)
class Ins:
    """追蹤修訂的插入文字（w:ins），接受修訂後要保留。"""
    text: str


@dataclass(frozen=True)
class Del:
    """追蹤修訂的刪除文字（w:del），接受修訂後要排除。"""
    text: str


def accepted(segments) -> str:
    """接受所有修訂後的文字。"""
    if isinstance(segments, str):
        return segments
    return "".join(s if isinstance(s, str) else s.text if isinstance(s, Ins) else ""
                   for s in segments)


def S(start: str, end: str) -> tuple[int, int]:
    def ms(t: str) -> int:
        m, s = t.split(":")
        return (int(m) * 60 + int(s)) * 1000
    return ms(start), ms(end)


@dataclass
class Item:
    title: str
    ranges: list
    desc: object                      # str 或含 Ins/Del 的 list
    terms: list                       # 字幕裡會出現的關鍵詞（除了刻意錯置的段落，都出自大綱）
    sep: str = "--"                   # 時間區間分隔符號
    wide_colon: bool = False          # 時間用全形冒號
    student_note: str | None = None
    note_standalone: bool = False     # 學生版編註獨立成一段
    old_range: tuple | None = None    # 追蹤修訂前的舊時間（第一段）
    inserted: bool = False            # 整段是追蹤修訂插入的


@dataclass
class Unit:
    no: int
    title: object
    range: tuple
    core: object
    items: list
    header_sep: str = " – "
    core_in_table: bool = False
    auto_number: bool = False         # Word 自動編號（numPr），文字裡沒有「1.」
    num_sep: str = ". "
    half_paren: bool = False
    items_in_nested_table: bool = False


@dataclass
class Axis:
    no: int
    title: object
    unit_nos: list
    ranges: list
    keywords: str = ""


UNITS = [
    Unit(1, "法師正統法服與東南亞小法發展現況", S("00:00", "05:40"),
         ["認識正規法服的組成，以及小法在東南亞的", Del("簡介"), Ins("傳承現況")],
         [Item("正規法服組成", [S("00:00", "00:37"), S("02:20", "03:02")],
               "頭巾、法裙、肚兜與腰帶的名稱和穿戴順序", ["法服", "頭巾", "法裙", "肚兜", "腰帶"]),
          Item("派別服飾差異", [S("00:38", "01:52")], "閭山派與三奶派在服飾顏色上的區別",
               ["派別", "服飾", "閭山派", "三奶派"]),
          Item("法服穿戴禁忌", [S("01:53", "02:19")], "穿戴法服前後的禁忌與行止",
               ["禁忌", "穿戴", "法服"]),
          Item("東南亞小法發展現況", [S("03:03", "05:40")],
               "新加坡與馬來西亞宮壇的傳承方式和招生困境",
               ["東南亞", "新加坡", "馬來西亞", "宮壇", "傳承"])]),
    Unit(2, "拜師禮儀與師承倫理", S("05:52", "09:05"),
         "理解拜師的意義，以及師徒之間應守的分寸",
         [Item("拜師前的準備", [S("05:52", "07:00")], "稟告家人、備妥供品與紅包",
               ["拜師", "家人", "供品", "紅包"]),
          Item("拜師儀式流程", [S("07:01", "08:10")], "上香、敬茶、行禮與師父開示的先後",
               ["上香", "敬茶", "行禮", "開示"], old_range=S("07:01", "07:50")),
          Item("師承倫理與戒律", [S("08:11", "09:05")], "尊師重道，不得私自對外傳授",
               ["師承", "戒律", "尊師重道", "傳授"], wide_colon=True)],
         core_in_table=True, half_paren=True),
    Unit(3, ["法器認識", Ins("與擲杯請示")], S("09:05", "12:30"),
         "熟悉常用法器的用途，學會用擲杯向神明請示",
         [Item("常用法器介紹", [S("09:05", "10:19")], "法索、帝鐘、龍角與法尺的用途",
               ["法器", "法索", "帝鐘", "龍角", "法尺"]),
          # 刻意錯置：大綱說擲杯，這段字幕卻在講遶境行程
          Item("擲杯的判讀方式", [S("10:20", "11:30")], "聖杯、笑杯、陰杯的判讀與擲杯次數",
               ["神轎", "陣頭", "路線", "交通管制", "便當"]),
          Item("法器的保存與清淨", [S("11:31", "12:05")], "法器收藏的位置與清淨方式",
               ["法器", "收藏", "清淨"])]),
    Unit(4, "各派別法服規範與辨識", S("13:10", "15:06"), "從顏色與配件辨識不同派別的法服規範",
         [Item("紅頭與黑頭的辨識", [S("13:10", "14:05")], "紅頭法師與黑頭法師在頭巾上的差別",
               ["紅頭", "黑頭", "法師", "頭巾"], sep="–"),
          Item("頭巾與法裙的配色", [S("14:06", "15:06")], "五方配色與各宮壇的自訂規範",
               ["配色", "法裙", "五方", "規範"], sep="–")],
         core_in_table=True),
    Unit(5, "請神科儀與咒語唸誦", S("15:06", "17:30"), "掌握請神的步驟與唸誦的節奏",
         [Item("請神的步驟", [S("15:06", "15:55")], "淨口、上香、唸請神咒、迎駕",
               ["請神", "淨口", "迎駕", "步驟"]),
          Item("咒語唸誦的節奏", [S("15:56", "16:40")], "唸咒時的呼吸、斷句與鑼鼓配合",
               ["咒語", "唸誦", "節奏", "呼吸", "斷句"]),
          Item("起乩時的護持", [S("16:41", "17:30")], "護持人員的站位與應變",
               ["護持", "起乩", "站位", "應變"],
               student_note="起乩時的刺激手法具危險性，文字版不予記載。")],
         header_sep="--", auto_number=True),
    Unit(6, "操營結界與安五營", S("17:30", "19:53"), "認識五營兵將與結界的次序",
         [Item("五營兵將的配置", [S("17:30", "18:40")], "東南西北四營與中營的旗色與兵將",
               ["五營", "兵將", "旗色", "中營"], sep="–"),
          Item("結界安營的步驟", [S("18:41", "19:53")], "插營旗、結界、調兵的先後次序",
               ["結界", "安營", "營旗", "調兵"], sep="–")],
         core_in_table=True, num_sep="、"),
    Unit(7, "淨身淨壇與敕水科儀", S("19:51", "22:40"), "科儀開始前的清淨功夫",
         [Item("淨身的準備", [S("19:51", "21:10")], "齋戒、沐浴與淨身水的調配",
               ["淨身", "齋戒", "沐浴", "淨身水"]),
          Item("淨壇與敕水", [S("21:11", "22:40")], "敕水、灑淨與壇場的方位",
               ["淨壇", "敕水", "灑淨", "壇場"], inserted=True)],
         auto_number=True),
    Unit(8, "五寶意義與操寶安全", S("22:55", "25:26"), "了解五寶的象徵，以安全為第一原則",
         [Item("五寶的名稱與意義", [S("22:55", "23:50")], "七星劍、鯊魚劍、銅棍、月斧、刺球的象徵",
               ["五寶", "七星劍", "鯊魚劍", "銅棍", "月斧"], sep="～"),
          Item("操寶的安全原則", [S("23:51", "24:35")], "師父在場、器械檢查與救護準備",
               ["操寶", "安全", "器械", "救護"],
               student_note="實際穿刺手法屬危險操作，本版省略。", note_standalone=True),
          Item("事後照護與禁忌", [S("24:36", "25:26")], "休息、照護與飲食上的禁忌",
               ["照護", "休息", "飲食", "禁忌"])],
         header_sep="—", num_sep="．"),
    Unit(9, "法服保養與出陣實務", S("25:26", "31:25"), "讓法服耐用又合乎出陣禮節",
         [Item("出陣前的法服檢查", [S("25:26", "27:20")], "檢查縫線、扣帶與頭巾是否牢固",
               ["出陣", "檢查", "縫線", "扣帶"]),
          Item("汗濕與清洗保養", [S("27:21", "29:10")], "陰乾、手洗與避免褪色",
               ["清洗", "陰乾", "手洗", "褪色"]),
          Item("收納與交接", [S("29:11", "30:00")], "收納袋、清冊與交接登記",
               ["收納", "清冊", "交接", "登記"]),
          Item("現場問答與經驗分享", [S("30:01", "31:25")], "學員提問與講師回應",
               [])],
         auto_number=True),
    Unit(10, "結語與學習建議", S("31:40", "34:30"), "規劃下一階段的學習次第",
         [Item("學習次第建議", [S("31:40", "33:00")], "先禮儀、次經咒、後科儀",
               ["次第", "禮儀", "經咒", "科儀"]),
          Item("作業提醒與下次預告", [S("33:01", "34:30")], "心得作業、服裝量身與下次上課日期",
               ["作業", "量身", "下次上課", "心得"])],
         items_in_nested_table=True),
]

# 主軸 01 的三段時間照需求 4.3 的範例；其中第一段只是第一單元的一部分
AXES = [
    Axis(1, "法服與派別規範", [1, 4, 9],
         [S("00:38", "01:52"), S("13:10", "15:06"), S("25:26", "31:25")], "法服、派別、保養"),
    Axis(2, "拜師與師承倫理", [2], [S("05:52", "09:05")], "拜師、戒律"),
    Axis(3, ["法器與", Ins("請示")], [3], [S("09:05", "12:30")], "法器、擲杯"),
    Axis(4, "請神與咒語", [5], [S("15:06", "17:30")], "請神、唸誦"),
    Axis(5, "營兵結界與淨壇", [6, 7], [S("17:30", "22:40")], "五營、淨壇"),
    Axis(6, "五寶與操寶安全", [8], [S("22:55", "25:26")], "五寶、安全"),
    Axis(7, "傳承與學習建議", [10], [S("31:40", "34:30")], "次第、作業"),
]

# 整段被追蹤修訂刪除的舊細項：解析結果裡不可以出現
GHOST_ITEM = {"unit_no": 5, "after_item_no": 2, "title": "舊版請神注意事項",
              "range": S("17:00", "17:20"), "desc": "此段已併入上一項"}

# 手寫的設計值；產生器會用區間運算驗證大綱內容確實如此
DESIGNED_OVERLAPS = [{"span": S("19:51", "19:53"), "items": [[6, 2], [7, 1]]}]
DESIGNED_OUTLINE_GAPS = [S("05:40", "05:52"), S("12:30", "13:10"), S("22:40", "22:55"),
                         S("31:25", "31:40"), S("34:30", "35:00")]
DESIGNED_ITEM_GAPS_OVER_5S = [S("05:40", "05:52"), S("12:05", "13:10"), S("22:40", "22:55"),
                              S("31:25", "31:40"), S("34:30", "35:00")]
DESIGNED_AXIS_MISMATCH = [1]

REVIEW_NOTES = [
    {"text": "第六單元結束時間 00:19:53 與第七單元開始時間 00:19:51 重疊約 2 秒，待確認。",
     "ranges": [], "times_ms": [S("19:53", "19:51")[0], S("19:53", "19:51")[1]],
     "unit_no": 6, "item_no": None},
    {"text": "第三單元第 2 項（00:10:20--00:11:30）內容疑似與擲杯無關，請回放確認。",
     "ranges": [S("10:20", "11:30")], "times_ms": [], "unit_no": 3, "item_no": 2},
    {"text": "00:12:30 – 00:13:10 原稿未編入任何單元。",
     "ranges": [S("12:30", "13:10")], "times_ms": [], "unit_no": None, "item_no": None},
]


# ---------------------------------------------------------------- 大綱文字

def format_range(rng, sep="--", wide_colon=False) -> str:
    text = f"{hms(rng[0])}{sep}{hms(rng[1])}"
    return text.replace(":", "：") if wide_colon else text


def item_times_raw(item: Item) -> str:
    return "、".join(format_range(r, item.sep, item.wide_colon) for r in item.ranges)


def axis_line(axis: Axis) -> str:
    units = "、".join(CN_NUM[n] for n in axis.unit_nos)
    times = "；".join(format_range(r) for r in axis.ranges)
    return f"對應原課程：單元{units}｜{times}"


def unit_header_time(unit: Unit) -> str:
    return format_range(unit.range, unit.header_sep)


# ---------------------------------------------------------------- 區間運算

def union(ranges):
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [tuple(x) for x in out]


def complement(ranges, total, min_len=500):
    gaps, t = [], 0
    for a, b in union(ranges):
        if a - t >= min_len:
            gaps.append((t, a))
        t = max(t, b)
    if total - t >= min_len:
        gaps.append((t, total))
    return gaps


def item_overlaps():
    flat = [((u.no, i), r) for u in UNITS for i, item in enumerate(u.items, 1) for r in item.ranges]
    found = []
    for x, (key_a, a) in enumerate(flat):
        for key_b, b in flat[x + 1:]:
            lo, hi = max(a[0], b[0]), min(a[1], b[1])
            if key_a != key_b and lo < hi:
                found.append({"span": (lo, hi), "items": sorted([list(key_a), list(key_b)])})
    return found


def outline_gaps():
    ranges = [u.range for u in UNITS] + [r for u in UNITS for i in u.items for r in i.ranges]
    return complement(ranges, DURATION_MS)


def item_gaps_over_5s():
    return complement([r for u in UNITS for i in u.items for r in i.ranges], DURATION_MS, 5001)


def axis_mismatches():
    return [a.no for a in AXES
            if union(a.ranges) != union([UNITS[n - 1].range for n in a.unit_nos])]


# ---------------------------------------------------------------- 逐字稿

# 沒有字幕的視窗（加上前後字幕間隔後就是 >2 秒的靜音）
SILENCE_WINDOWS = [(0, 3000), (200_000, 206_000), (455_000, 460_000), (1_330_000, 1_334_000),
                   (1_360_000, 1_375_000), (1_600_000, 1_607_000), (1_885_000, 1_900_000),
                   (2_092_000, DURATION_MS)]

# 讓某些主題的字幕邊界偏離大綱時間，製造「切點落在句子中間」的情況
BOUNDARY_SHIFTS = {421_000: 1400, 956_000: -1600}

# 大綱以外（或重疊區）的主題起點
EXTRA_TOPICS = {340_000: "gap_lights", 725_000: "gap_unit3_tail", 750_000: "gap_divination",
                1_191_000: "overlap_u6_u7", 1_193_000: (7, 1), 1_360_000: "gap_silent_1",
                1_885_000: "gap_silent_2", 2_070_000: "gap_closing"}

# 指定句子：主題 -> {該主題內第幾句（0 起算）: (文字, 標籤, 群組)}
SPECIALS = {
    (1, 1): {2: ("正規的法符一定要包含頭巾跟法裙", "typo", "T1")},
    (1, 2): {3: ("接下來我們要看的是派別", "restart_drop", "R1"),
             4: ("接下來我們要看的是派別服飾的差異", "restart_keep", "R1")},
    (2, 1): {5: ("拜師之前一定要先跟家裡的人講清楚", "repeat_first", "P1"),
             7: ("拜師之前一定要先跟家裡的人講清楚", "repeat_again", "P1")},
    "gap_lights": {0: ("欸後面那位同學幫忙開燈一下", "offtopic", "O1"),
                   1: ("麥克風好像沒有聲音了", "offtopic", "O1"),
                   2: ("好等一下我們就繼續", "offtopic", "O1")},
    "gap_unit3_tail": {0: ("剛剛講到法器順便提一個小故事", None, None),
                       1: ("我師公那支法尺傳了三代", None, None),
                       2: ("木頭都摸到發亮了", None, None),
                       3: ("後來搬家差一點弄丟", None, None),
                       4: ("全家翻了兩天才找到", None, None),
                       5: ("所以收的地方一定要固定", None, None)},
    "gap_divination": {0: ("對了剛剛漏掉擲杯要怎麼看", None, None),
                       1: ("一正一反叫做聖杯表示神明同意", None, None),
                       2: ("兩個平面朝上是笑杯", None, None),
                       3: ("兩個凸面朝上就是陰杯", None, None),
                       4: ("咱台語講跋杯就是擲杯", None, None),
                       5: ("通常要連續三個聖杯才算數", None, None),
                       6: ("問事情之前先稟明姓名地址", None, None),
                       7: ("出現笑杯代表問題要再講清楚", None, None),
                       8: ("陰杯的話就不要硬凹", None, None),
                       9: ("擲杯的力道輕輕放下就可以", None, None)},
    (5, 1): {1: ("這支麥克風是不是快沒電了", "offtopic", "O2"),
             2: ("喂喂後排聽得到嗎", "offtopic", "O2")},
    (5, 2): {4: ("唸咒的時候呼吸要", "restart_drop", "R2"),
             5: ("唸咒的時候呼吸要跟著鑼鼓走", "restart_keep", "R2")},
    (8, 2): {3: ("器械沒有檢查過絕對不可以拿起來", "repeat_first", "P2"),
             5: ("器械沒有檢查過絕對不可以拿起來", "repeat_again", "P2")},
    "overlap_u6_u7": {0: ("營安好了接著換淨身", "overlap", None)},
    (9, 1): {4: ("出陣之前先檢查法符有沒有脫線", "typo", "T2")},
    "gap_closing": {0: ("好今天的內容就先上到這邊", None, None),
                    1: ("走之前幫忙把椅子疊好", None, None),
                    2: ("最後一個人記得關燈", "offtopic", "O3"),
                    3: ("麥克風記得拿回辦公室", "offtopic", "O3")},
}

# 讓這些主題裡的某幾句和前一句首尾相接（剪映常見），不留空隙
TOUCHING = {(6, 1): [4, 9]}

OFFTOPIC_KEYWORDS = ["開燈", "關燈", "麥克風", "聽得到", "聽得見", "有沒有聲音", "等一下", "稍等",
                     "投影", "電腦", "測試", "喂"]
DIVINATION_TERMS = ["擲杯", "跋杯", "博杯", "聖杯", "笑杯", "陰杯"]
MISMATCH_ITEM = (3, 2)
UNKNOWN_ITEM = (9, 4)

_OPENERS = ["", "那", "然後", "所以說", "大家注意", "老師傅常講", "咱這馬看", "我補充一下", "OK",
            "基本上", "以前我們學的時候", "其實", "再來", "重點是", "你們回去想想", "講白一點"]
_PREDICATES = ["要特別留意", "每個地方做法不太一樣", "千萬不能省略", "新人最容易搞錯", "筆記要抄下來",
               "跟書上寫的有點出入", "是很基本的功夫", "一定要照順序來", "不是看看就會",
               "要多練幾次才熟", "這個 step 很重要", "咱愛記得清楚", "問過師父再決定",
               "背後是有道理的", "現在很少人講究了", "示範給你們看比較快", "會直接影響整場的氣氛",
               "不要自己亂改", "下禮拜會抽問", "老一輩非常在意", "做錯了要重來", "千萬別貪快"]
_GENERIC_SUBJECTS = ["剛剛那個問題", "我自己的情況", "那一年發生的事", "那位前輩的說法",
                     "你朋友遇到的狀況", "以前的老規矩", "年輕人的想法", "大家私下聊的"]
_GENERIC_PREDICATES = ["我覺得見仁見智", "真的很難一句話講完", "後來也就習慣了", "其實沒有那麼嚴重",
                       "你問十個人有十種答案", "到現在還是很有印象", "就看各人的緣分",
                       "講起來有一點好笑", "不用想得太複雜", "慢慢就會懂了", "我也是聽別人說的",
                       "有機會再細聊", "心誠比較要緊", "當時大家都愣住", "所以不要緊張",
                       "回頭看很值得", "每個人體會不同", "沒有標準答案啦", "問清楚比較好",
                       "自己多觀察就知道", "這個我不敢亂講", "先這樣記著就好"]


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    return "".join(ch for ch in text if unicodedata.category(ch)[0] in "LN")


def bigram_jaccard(a: str, b: str) -> float:
    ga = {a[i:i + 2] for i in range(len(a) - 1)}
    gb = {b[i:i + 2] for i in range(len(b) - 1)}
    return len(ga & gb) / len(ga | gb) if ga | gb else 0.0


def too_similar(a: str, b: str, threshold: float) -> bool:
    a, b = normalize(a), normalize(b)
    return a.startswith(b) or b.startswith(a) or bigram_jaccard(a, b) >= threshold


@dataclass
class Cue:
    index: int
    start_ms: int
    end_ms: int
    text: str
    topic: object
    tag: str | None = None
    group: str | None = None
    freq_hz: int = field(default=440)


def topic_blocks():
    starts = {r[0]: (u.no, i) for u in UNITS for i, item in enumerate(u.items, 1) for r in item.ranges}
    starts.update(EXTRA_TOPICS)
    ordered = sorted((s + BOUNDARY_SHIFTS.get(s, 0), topic) for s, topic in starts.items())
    ends = [s for s, _ in ordered[1:]] + [DURATION_MS]
    return [(s, e, topic) for (s, topic), e in zip(ordered, ends)]


def pieces_without_silence(start, end):
    for lo, hi in SILENCE_WINDOWS:
        if lo < end and start < hi:
            if start < lo:
                yield from pieces_without_silence(start, lo)
            if hi < end:
                yield from pieces_without_silence(hi, end)
            return
    if end - start >= 1500:
        yield start, end


def _terms_for(topic):
    if isinstance(topic, tuple) and topic != UNKNOWN_ITEM:
        return UNITS[topic[0] - 1].items[topic[1] - 1].terms
    return []


def _make_sentence(rng, topic, used, avoid):
    terms = _terms_for(topic)
    for _ in range(2000):
        if terms:
            text = rng.choice(_OPENERS) + rng.choice(terms) + rng.choice(_PREDICATES)
        else:
            text = rng.choice(_GENERIC_SUBJECTS) + rng.choice(_GENERIC_PREDICATES)
        if text not in used and not any(too_similar(text, other, 0.4) for other in avoid):
            return text
    raise RuntimeError(f"無法為主題 {topic} 產生不重複的句子")


def build_cues() -> list[Cue]:
    rng = random.Random(SEED)
    timed = []                                  # (start, end, topic, 主題內序號)
    counters: dict = {}
    for start, end, topic in topic_blocks():
        for a, b in pieces_without_silence(start, end):
            n = max(1, round((b - a) / 4000))
            slot = (b - a) / n
            for i in range(n):
                s = a + round(i * slot) + rng.randrange(10, 31) * 10
                e = a + round((i + 1) * slot) - rng.randrange(10, 61) * 10
                k = counters.get(topic, 0)
                counters[topic] = k + 1
                timed.append([s // 10 * 10, e // 10 * 10, topic, k])

    for topic, specials in SPECIALS.items():
        if max(specials) >= counters.get(topic, 0):
            raise RuntimeError(f"主題 {topic} 只有 {counters.get(topic, 0)} 句，放不下指定句子")

    used = {text for sp in SPECIALS.values() for text, _, _ in sp.values()}
    cues: list[Cue] = []
    for s, e, topic, k in timed:
        if k in TOUCHING.get(topic, []):
            s = cues[-1].end_ms
        special = SPECIALS.get(topic, {}).get(k)
        if special:
            text, tag, group = special
        else:
            tag = group = None
            avoid = [c.text for c in cues[-8:]] + [t for t, _, _ in SPECIALS.get(topic, {}).values()]
            text = _make_sentence(rng, topic, used, avoid)
        used.add(text)
        idx = len(cues) + 1
        cues.append(Cue(idx, s, e, text, topic, tag, group, freq_hz=400 + 50 * (idx % 12)))
    return cues


def render_srt(cues) -> str:
    return "".join(f"{c.index}\n{srt_time(c.start_ms)} --> {srt_time(c.end_ms)}\n{c.text}\n\n"
                   for c in cues)


def silences(cues, duration_ms=DURATION_MS, min_ms=2000):
    """沒有任何字幕（＝沒有音頻）且至少 min_ms 的區間。"""
    out = []
    for a, b in complement([(c.start_ms, c.end_ms) for c in cues], duration_ms, min_ms):
        out.append((a, b))
    return out


# ---------------------------------------------------------------- 標準答案

def _rng(r):
    return {"start_ms": r[0], "end_ms": r[1]}


def _cue_ref(c: Cue):
    return {"srt_index": c.index, "start_ms": c.start_ms, "end_ms": c.end_ms, "text": c.text}


def expected_outline() -> dict:
    axes = [{"no": a.no, "title": accepted(a.title), "unit_nos": a.unit_nos,
             "ranges": [dict(_rng(r), raw=format_range(r)) for r in a.ranges]} for a in AXES]
    units = []
    for u in UNITS:
        items = []
        for no, it in enumerate(u.items, 1):
            items.append({
                "no": no, "title": it.title, "desc": accepted(it.desc),
                "ranges": [dict(_rng(r), raw=format_range(r, it.sep, it.wide_colon))
                           for r in it.ranges],
                "student_note": it.student_note,
                "auto_numbered": u.auto_number,
                "tracked_insert": it.inserted or it.old_range is not None,
            })
        units.append({"no": u.no, "title": accepted(u.title),
                      "range": dict(_rng(u.range), raw=unit_header_time(u)),
                      "core": accepted(u.core), "items": items})
    return {
        "format": "smartcut-fixture/outline", "version": 1,
        "duration_ms": DURATION_MS,
        "course": {"title": COURSE_TITLE, "date_text": COURSE_DATE_TEXT, "date_iso": COURSE_DATE_ISO},
        "axes": axes,
        "units": units,
        "review_notes": [dict(n, ranges=[_rng(r) for r in n["ranges"]]) for n in REVIEW_NOTES],
        "overlaps": [{"span": _rng(o["span"]), "items": o["items"]} for o in DESIGNED_OVERLAPS],
        "gaps": [_rng(r) for r in DESIGNED_OUTLINE_GAPS],
        "item_level_gaps_over_5s": [_rng(r) for r in DESIGNED_ITEM_GAPS_OVER_5S],
        "axis_mismatch_axis_nos": DESIGNED_AXIS_MISMATCH,
        "deleted_by_tracked_changes": {
            "item_title": GHOST_ITEM["title"],
            "texts": [GHOST_ITEM["title"], "簡介", format_range(UNITS[1].items[1].old_range)],
        },
    }


def expected_transcript(cues) -> dict:
    def grouped(prefix_tags):
        groups: dict = {}
        for c in cues:
            if c.tag in prefix_tags:
                groups.setdefault(c.group, []).append(c)
        return groups

    disfluencies = []
    for gid, (first, second) in grouped({"restart_drop", "restart_keep"}).items():
        disfluencies.append({"id": gid, "kind": "restart", "remove": _cue_ref(first),
                             "keep": _cue_ref(second)})
    for gid, (first, second) in grouped({"repeat_first", "repeat_again"}).items():
        # 重複句保留哪一次由實作決定：兩句擇一刪除都算正確
        disfluencies.append({"id": gid, "kind": "repeat", "either_of": [_cue_ref(first), _cue_ref(second)]})

    item = UNITS[MISMATCH_ITEM[0] - 1].items[MISMATCH_ITEM[1] - 1]
    divination = [c for c in cues if c.topic == "gap_divination"]
    overlap = DESIGNED_OVERLAPS[0]["span"]

    boundaries = sorted({t for u in UNITS for it in u.items for r in it.ranges for t in r})
    mid_cue = [{"time_ms": t, "srt_index": c.index} for t in boundaries
               for c in cues if c.start_ms < t < c.end_ms]

    return {
        "format": "smartcut-fixture/transcript", "version": 1,
        "cue_count": len(cues),
        "srt_sha1": hashlib.sha1(render_srt(cues).encode("utf-8")).hexdigest(),
        "encoding": "utf-8",
        "disfluencies": disfluencies,
        "offtopic": [_cue_ref(c) for c in cues if c.tag == "offtopic"],
        "typos": [dict(_cue_ref(c), original="法符", suggestion="法服",
                       char_start=c.text.index("法符")) for c in cues if c.tag == "typo"],
        "mismatch": [{
            "unit_no": MISMATCH_ITEM[0], "item_no": MISMATCH_ITEM[1],
            "range": _rng(item.ranges[0]), "expected_verdict": "mismatch_suspect",
            "outline_topic_terms": DIVINATION_TERMS,
            "actual_topic_terms": item.terms,
            "better_span": {"start_ms": divination[0].start_ms, "end_ms": divination[-1].end_ms},
        }],
        "unknown_items": [{"unit_no": UNKNOWN_ITEM[0], "item_no": UNKNOWN_ITEM[1],
                           "expected_verdict": "unknown"}],
        "overlap_cues": [_cue_ref(c) for c in cues
                         if c.start_ms < overlap[1] and overlap[0] < c.end_ms],
        "touching_cue_pairs": [[a.index, b.index] for a, b in zip(cues, cues[1:])
                               if a.end_ms == b.start_ms],
        "outline_times_inside_a_cue": mid_cue,
    }


def expected_media(cues) -> dict:
    return {
        "format": "smartcut-fixture/media", "version": 1,
        "duration_ms": DURATION_MS,
        "width": 640, "height": 360, "fps": 10, "audio_rate": 48000,
        "variants": [
            {"file": "lesson_gop1.mp4", "vcodec": "h264", "acodec": "aac", "gop_ms": 1000},
            {"file": "lesson_gop8.mp4", "vcodec": "h264", "acodec": "aac", "gop_ms": 8000},
            {"file": "lesson_pcm.mov", "vcodec": "h264", "acodec": "pcm_s16le", "gop_ms": 1000},
            {"file": "lesson.mkv", "vcodec": "h264", "acodec": "aac", "gop_ms": 1000},
        ],
        "tone": {"rule": "freq_hz = 400 + 50 * (srt_index % 12)", "amplitude_dbfs": -12},
        "silence_detect": {"noise_db": -35, "min_dur_ms": 2000, "tolerance_ms": 50},
        "silences": [_rng(r) for r in silences(cues)],
    }
