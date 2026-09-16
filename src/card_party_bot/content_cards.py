from __future__ import annotations

from dataclasses import dataclass
import random
from typing import Protocol, Sequence, TypeVar


STORY_CATEGORY_NAMES = {
    "character": "角色",
    "location": "地點",
    "object": "物件",
    "event": "事件",
    "conflict": "衝突",
    "mood": "氣氛",
    "goal": "目標",
    "secret": "秘密",
}

STORY_DECK: dict[str, tuple[str, ...]] = {
    "character": (
        "失去部分記憶的醫生", "正在逃亡的學者", "退休後重新接案的傭兵", "從不說謊的騙子",
        "害怕黑暗的守夜人", "總是提前知道壞消息的郵差", "沒有名字的旅人", "被誤認成英雄的普通人",
        "想離開家族事業的繼承人", "只在雨天出現的偵探", "從戰場回來卻無法回家的士兵", "正在尋找失蹤老師的學生",
        "被所有人遺忘的演員", "從不接受報酬的賞金獵人", "只記得未來、不記得過去的人", "擅長模仿他人的街頭藝人",
        "不相信神明的祭司", "被迫接任王位的次子", "偷偷研究禁忌技術的工程師", "每晚都會夢見同一座城市的人",
    ),
    "location": (
        "沒有出口的車站", "停電中的醫院", "半沉入海中的城市", "永遠停在午夜的旅館",
        "被封鎖多年的地下實驗室", "沒有任何地圖記載的小鎮", "只在退潮時出現的道路", "被森林吞沒的遊樂園",
        "漂浮在雲層上的市場", "所有鐘都走反方向的廣場", "沒有人居住卻燈火通明的公寓", "只允許陌生人進入的圖書館",
        "每天會改變格局的宅邸", "永久停靠在港口的豪華郵輪", "遺留大量未寄出信件的郵局", "城市最深處的廢棄捷運月台",
        "所有門都通往不同季節的長廊", "位於國境線上的無人餐館", "已經倒閉卻仍在營業的電影院", "只能從夢中抵達的海岸",
    ),
    "object": (
        "沒有寄件人的信", "每天午夜會自己響起的電話", "永遠顯示錯誤時間的手錶", "缺少最後一頁的日記",
        "只能打開一次的盒子", "寫著陌生人名字的鑰匙", "從未拍過卻已有照片的相機", "無法刪除內容的錄音帶",
        "會改變文字內容的書", "一枚不知道屬於哪個國家的硬幣", "沾著乾涸海水的地圖", "只能在鏡子裡看見的戒指",
        "沒有刀刃卻會留下傷口的刀", "每次打開都少一件東西的行李箱", "記錄明天日期的報紙", "永遠只剩一格電的手機",
        "裝著陌生人指紋的玻璃杯", "無法辨識語言的錄音檔", "寄給已死之人的生日卡片", "一把只會打開不存在房間的鑰匙",
    ),
    "event": (
        "有人突然消失", "全城同時收到同一封簡訊", "某個已死的人重新出現", "所有電子設備同時失效",
        "一場宴會中沒有人記得主人是誰", "城市宣布今晚禁止任何人入睡", "所有鏡子突然映出不同景象", "某個人醒來後發現所有人都認識自己",
        "一棟建築在一夜之間多出一層", "廣播開始播放尚未發生的新聞", "所有出口同時被封鎖", "一名陌生人聲稱世界將在七天後重置",
        "某個熟人突然堅稱彼此從未見過", "天空出現從未存在過的星座", "所有動物開始逃離城市", "一段不存在的監視器畫面被公開",
        "某人收到自己未來寄來的包裹", "一場事故發生，但沒有人受傷也沒有人記得原因", "整座城市停電後只有一間房子亮著", "所有人的手機同時收到倒數計時",
    ),
    "conflict": (
        "必須在真相與重要的人之間做選擇", "兩個人都聲稱自己才是真正的本人", "唯一的證人拒絕說出真相", "完成任務就必須犧牲另一個人",
        "敵人掌握了主角最需要的情報", "所有證據都指向一個不可能犯案的人", "主角發現自己一直站在錯的一方", "合作對象隱瞞了最關鍵的資訊",
        "唯一安全的地方即將被摧毀", "必須相信一個曾經背叛自己的人", "時間只夠救一邊", "成功的方法會造成更大的問題",
        "最可信任的人提出完全相反的證詞", "想保護的人拒絕接受保護", "任務本身其實是陷阱", "主角與敵人有共同目標",
        "真相公開後會傷害無辜者", "所有選項都會失去某樣重要事物", "必須在規則與結果之間選擇", "對手其實沒有說謊",
    ),
    "mood": (
        "壓抑", "荒謬", "溫柔", "不安", "懷舊", "孤獨", "夢幻", "詭異", "平靜", "緊迫",
        "悲涼", "浪漫", "冷漠", "混亂", "神秘", "希望", "疲憊", "疏離", "歡樂", "末日感",
    ),
    "goal": (
        "找到失蹤的人", "證明自己的清白", "把某樣東西送到目的地", "阻止一場即將發生的事故",
        "逃離封鎖區", "揭開一個被隱藏多年的秘密", "說服某人改變決定", "找回被奪走的記憶",
        "保護一名陌生人", "完成死者留下的委託", "讓兩個敵對群體合作", "找到真正的出口",
        "確認某個人是否還活著", "偷走一件不應存在的物品", "讓所有人安全撐到天亮", "找出誰在說謊",
        "阻止某項實驗完成", "把真相帶回外界", "找到事件開始的第一個原因", "決定是否要公開真相",
    ),
    "secret": (
        "主角其實早就來過這裡", "有人隱瞞了真正的身分", "事件其實曾經發生過一次", "其中一名同伴不是人類",
        "主角手上的物品才是事件源頭", "失蹤者其實是自願離開", "所有人都記錯了同一件事", "某個敵人一直在暗中保護主角",
        "任務發布者已經死亡", "真正的目標不是表面上的任務", "城市本身正在改變居民記憶", "主角收到的訊息其實是自己留下的",
        "最重要的證據是偽造的", "某人知道結局但拒絕說明", "現在所在的位置並不是真實世界", "有人故意讓主角找到這些線索",
        "主角與事件核心人物有血緣關係", "所有人都被監視", "所謂事故其實是刻意安排", "真相被發現後，所有人都會失去某段記憶",
    ),
}

STORY_PRESETS: dict[str, tuple[str, dict[str, int]]] = {
    "three": ("三元素", {"character": 1, "location": 1, "event": 1}),
    "full": ("完整故事包", {"character": 1, "location": 1, "object": 1, "event": 1, "conflict": 1, "mood": 1}),
    "character": ("角色靈感", {"character": 1, "goal": 1, "secret": 1}),
    "hook": ("劇情鉤子", {"event": 1, "conflict": 1, "secret": 1}),
}


@dataclass(frozen=True, slots=True)
class OracleCard:
    emoji: str
    name: str
    category: str
    keywords: tuple[str, ...]


ORACLE_CATEGORY_NAMES = {
    "nature": "自然",
    "animal": "動物",
    "object": "物件",
    "abstract": "抽象",
    "custom": "自訂",
}

ORACLE_DECK: tuple[OracleCard, ...] = (
    OracleCard("🌙", "月亮", "nature", ("直覺", "夜晚", "隱藏", "內在", "週期")),
    OracleCard("☀️", "太陽", "nature", ("清晰", "活力", "公開", "成功", "生命力")),
    OracleCard("🌊", "海浪", "nature", ("情緒", "流動", "適應", "釋放", "變化")),
    OracleCard("🔥", "火焰", "nature", ("行動", "熱情", "衝突", "能量", "轉化")),
    OracleCard("🌿", "植物", "nature", ("成長", "恢復", "耐心", "滋養", "自然")),
    OracleCard("❄️", "雪", "nature", ("停頓", "純淨", "冷靜", "距離", "沉澱")),
    OracleCard("🌧️", "雨", "nature", ("釋放", "低潮", "滋養", "清洗", "等待")),
    OracleCard("🌈", "彩虹", "nature", ("轉機", "希望", "連結", "多樣", "完成")),
    OracleCard("🌪️", "風暴", "nature", ("混亂", "劇變", "壓力", "突破", "不可控")),
    OracleCard("⭐", "星星", "nature", ("希望", "方向", "理想", "願景", "指引")),
    OracleCard("🐺", "狼", "animal", ("本能", "群體", "獨立", "忠誠", "界線")),
    OracleCard("🦋", "蝴蝶", "animal", ("轉變", "成長", "脫離", "輕盈", "新階段")),
    OracleCard("🐍", "蛇", "animal", ("蛻變", "警覺", "危險", "智慧", "更新")),
    OracleCard("🦉", "貓頭鷹", "animal", ("觀察", "知識", "夜晚", "洞察", "沉默")),
    OracleCard("🐈", "貓", "animal", ("自主", "好奇", "界線", "靈活", "敏銳")),
    OracleCard("🦊", "狐狸", "animal", ("機智", "適應", "策略", "隱藏", "靈活")),
    OracleCard("🦅", "鷹", "animal", ("視野", "目標", "距離", "自由", "判斷")),
    OracleCard("🐢", "烏龜", "animal", ("耐心", "防守", "穩定", "長期", "慢速")),
    OracleCard("🐝", "蜜蜂", "animal", ("合作", "勤勞", "群體", "秩序", "產出")),
    OracleCard("🦌", "鹿", "animal", ("敏感", "溫和", "警覺", "優雅", "直覺")),
    OracleCard("🔑", "鑰匙", "object", ("答案", "解鎖", "機會", "入口", "權限")),
    OracleCard("🕯️", "蠟燭", "object", ("微光", "希望", "專注", "脆弱", "持續")),
    OracleCard("🪞", "鏡子", "object", ("自我", "反映", "真相", "投射", "認知")),
    OracleCard("🧭", "指南針", "object", ("方向", "選擇", "定位", "探索", "修正")),
    OracleCard("⏳", "沙漏", "object", ("時間", "期限", "等待", "消耗", "不可逆")),
    OracleCard("🪶", "羽毛", "object", ("輕盈", "訊息", "自由", "細微", "放下")),
    OracleCard("⚓", "錨", "object", ("穩定", "停留", "安全", "束縛", "固定")),
    OracleCard("🎭", "面具", "object", ("角色", "隱藏", "表演", "身份", "偽裝")),
    OracleCard("📖", "書", "object", ("知識", "紀錄", "學習", "故事", "未知")),
    OracleCard("🚪", "門", "object", ("入口", "選擇", "轉換", "界線", "機會")),
    OracleCard("❤️", "心", "abstract", ("情感", "關係", "在意", "連結", "價值")),
    OracleCard("⚖️", "天秤", "abstract", ("平衡", "公平", "比較", "判斷", "取捨")),
    OracleCard("♾️", "無限", "abstract", ("循環", "延續", "無限可能", "重複", "長期")),
    OracleCard("✨", "閃光", "abstract", ("靈感", "注意", "突破", "亮點", "可能性")),
    OracleCard("💥", "爆發", "abstract", ("衝突", "突破", "突發", "釋放", "失控")),
    OracleCard("💫", "眩光", "abstract", ("混亂", "吸引", "暈眩", "變化", "未知")),
    OracleCard("🌀", "漩渦", "abstract", ("循環", "捲入", "失序", "中心", "轉變")),
    OracleCard("🔮", "水晶球", "abstract", ("預感", "未知", "想像", "可能性", "探索")),
    OracleCard("🧩", "拼圖", "abstract", ("線索", "組合", "缺口", "理解", "完成")),
    OracleCard("🕊️", "和平", "abstract", ("和解", "自由", "釋放", "平靜", "希望")),
)


T = TypeVar("T")


class Sampler(Protocol):
    def sample(self, population: Sequence[T], k: int) -> list[T]: ...


def draw_story_cards(
    counts: dict[str, int],
    source: str,
    custom_cards: dict[str, Sequence[str]],
    rng: Sampler = random,
) -> dict[str, list[str]]:
    if source not in {"built_in", "custom", "mixed"}:
        raise ValueError("未知的牌庫來源。")
    result: dict[str, list[str]] = {}
    for category, count in counts.items():
        if count < 0:
            raise ValueError("抽牌數量不能是負數。")
        pool: list[str] = []
        if source in {"built_in", "mixed"}:
            pool.extend(STORY_DECK.get(category, ()))
        if source in {"custom", "mixed"}:
            pool.extend(custom_cards.get(category, ()))
        if count > len(pool):
            raise ValueError(
                f"{STORY_CATEGORY_NAMES[category]}牌不足：需要 {count} 張，目前只有 {len(pool)} 張。"
            )
        if count:
            result[category] = rng.sample(pool, count)
    if not result:
        raise ValueError("至少要選一張故事卡。")
    return result


def draw_oracle_cards(
    count: int,
    source: str,
    custom_cards: Sequence[T],
    rng: Sampler = random,
) -> list[OracleCard | T]:
    if source not in {"built_in", "custom", "mixed"}:
        raise ValueError("未知的牌庫來源。")
    if not 1 <= count <= 10:
        raise ValueError("神諭卡一次只能抽 1～10 張。")
    pool: list[OracleCard | T] = []
    if source in {"built_in", "mixed"}:
        pool.extend(ORACLE_DECK)
    if source in {"custom", "mixed"}:
        pool.extend(custom_cards)
    if count > len(pool):
        raise ValueError(f"可用神諭卡不足：需要 {count} 張，目前只有 {len(pool)} 張。")
    return rng.sample(pool, count)
