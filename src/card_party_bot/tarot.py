from __future__ import annotations

from dataclasses import dataclass, field
import random


@dataclass(frozen=True, slots=True)
class TarotCard:
    id: str
    name: str
    name_zh: str
    arcana: str
    suit: str | None
    rank: str
    upright: tuple[str, ...]
    reversed: tuple[str, ...]


def _words(text: str) -> tuple[str, ...]:
    return tuple(text.split("、"))


_MAJORS = (
    ("The Fool", "愚者", "0", "新開始、自由、信任、冒險", "魯莽、遲疑、風險失衡、缺乏準備"),
    ("The Magician", "魔術師", "I", "意志、能力、創造、付諸行動", "操控、能力未用、計畫不實、方向分散"),
    ("The High Priestess", "女祭司", "II", "直覺、內在智慧、神祕、靜觀", "忽視直覺、祕密、封閉、表面判斷"),
    ("The Empress", "皇后", "III", "滋養、豐盛、創造力、感官", "過度照顧、依賴、創意受阻、忽略自己"),
    ("The Emperor", "皇帝", "IV", "結構、權威、穩定、界線", "僵化、控制、專斷、秩序失衡"),
    ("The Hierophant", "教皇", "V", "傳統、教導、信念、制度", "打破慣例、質疑權威、個人信念、束縛"),
    ("The Lovers", "戀人", "VI", "連結、選擇、價值一致、承諾", "失衡、價值衝突、關係疏離、猶豫"),
    ("The Chariot", "戰車", "VII", "意志、前進、自律、掌控方向", "失控、缺乏方向、阻礙、用力過度"),
    ("Strength", "力量", "VIII", "勇氣、耐心、溫柔力量、自信", "自我懷疑、脆弱、壓抑、失去耐心"),
    ("The Hermit", "隱者", "IX", "內省、獨處、尋找真理、指引", "孤立、逃避、拒絕指引、過度退縮"),
    ("Wheel of Fortune", "命運之輪", "X", "轉機、循環、變化、機遇", "阻滯、抗拒變化、壞時機、重複模式"),
    ("Justice", "正義", "XI", "公平、因果、誠實、責任", "不公、逃避責任、偏見、不誠實"),
    ("The Hanged Man", "倒吊人", "XII", "暫停、換位思考、放下、等待", "拖延、徒勞犧牲、抗拒、停滯"),
    ("Death", "死神", "XIII", "結束、轉化、放下、更新", "抗拒結束、停滯、害怕改變、難以放手"),
    ("Temperance", "節制", "XIV", "平衡、調和、耐心、適度", "失衡、極端、過量、缺乏協調"),
    ("The Devil", "惡魔", "XV", "束縛、慾望、執著、陰影", "鬆綁、看見限制、重拾自主、戒除"),
    ("The Tower", "高塔", "XVI", "劇變、崩解、真相揭露、突破", "抗拒劇變、延後崩解、內在動盪、餘震"),
    ("The Star", "星星", "XVII", "希望、療癒、靈感、信任", "失望、失去信心、疏離、希望微弱"),
    ("The Moon", "月亮", "XVIII", "潛意識、幻象、不安、直覺", "迷霧消退、壓抑情緒、誤解、恐懼釋放"),
    ("The Sun", "太陽", "XIX", "喜悅、活力、清晰、成功", "短暫低潮、過度樂觀、延遲喜悅、信心不足"),
    ("Judgement", "審判", "XX", "覺醒、反省、召喚、更新", "自我懷疑、拒絕反省、苛責、錯失召喚"),
    ("The World", "世界", "XXI", "完成、整合、成就、圓滿", "未完成、缺乏收尾、延誤、失去整體感"),
)


_MINORS = {
    "wands": (
        ("Ace", "權杖一", "靈感、新機會、潛能、熱情", "缺乏動力、延遲、創意受阻、錯失機會"),
        ("Two", "權杖二", "規劃、遠見、選擇、擴展", "害怕未知、規劃不足、選擇受限、停留舒適圈"),
        ("Three", "權杖三", "進展、遠景、拓展、等待成果", "延誤、阻礙、目光短淺、成果未到"),
        ("Four", "權杖四", "慶祝、安定、歸屬、里程碑", "關係不穩、家庭張力、延後慶祝、缺乏支持"),
        ("Five", "權杖五", "競爭、摩擦、意見衝突、磨合", "避免衝突、內在矛盾、和解、壓抑分歧"),
        ("Six", "權杖六", "勝利、認可、自信、進展", "自負、缺乏認可、挫敗、名聲受損"),
        ("Seven", "權杖七", "捍衛立場、勇氣、競爭、堅持", "疲憊、退讓、防禦過度、不知所措"),
        ("Eight", "權杖八", "快速進展、訊息、行動、流動", "延誤、混亂、急躁、溝通失準"),
        ("Nine", "權杖九", "韌性、警覺、最後防線、毅力", "倦怠、猜疑、固執、接近極限"),
        ("Ten", "權杖十", "責任、負擔、努力、承擔", "卸下負擔、過勞、責任失衡、難以委派"),
        ("Page", "權杖侍者", "好奇、探索、好消息、熱忱", "方向不明、壞消息、缺乏投入、點子未成熟"),
        ("Knight", "權杖騎士", "冒險、衝勁、魅力、快速行動", "衝動、魯莽、挫折、行動不穩"),
        ("Queen", "權杖皇后", "自信、熱情、獨立、吸引力", "嫉妒、易怒、自信不足、要求過多"),
        ("King", "權杖國王", "領導、遠見、創業精神、果斷", "專橫、衝動、期望過高、濫用力量"),
    ),
    "cups": (
        ("Ace", "聖杯一", "情感新生、愛、直覺、敞開", "情感壓抑、空虛、愛受阻、自我照顧不足"),
        ("Two", "聖杯二", "連結、互惠、合作、吸引", "失衡、誤解、分離、信任受損"),
        ("Three", "聖杯三", "友誼、慶祝、社群、共享", "過度放縱、八卦、孤立、第三方干擾"),
        ("Four", "聖杯四", "沉思、冷淡、重新評估、內省", "重新投入、覺察機會、走出停滯、接受"),
        ("Five", "聖杯五", "失落、悲傷、失望、懊悔", "接納、復原、寬恕、看見仍擁有的"),
        ("Six", "聖杯六", "回憶、純真、熟悉、善意", "困在過去、不成熟、告別舊事、理想化"),
        ("Seven", "聖杯七", "選項、幻想、想像、誘惑", "看清選擇、專注、幻滅、付諸決定"),
        ("Eight", "聖杯八", "離開、尋找意義、放下、轉向", "害怕離開、徘徊、逃避、再給機會"),
        ("Nine", "聖杯九", "滿足、願望實現、享受、感恩", "不滿、物質執著、願望落空、過度享樂"),
        ("Ten", "聖杯十", "情感圓滿、家庭、和諧、長久連結", "關係失和、價值衝突、破裂、表面幸福"),
        ("Page", "聖杯侍者", "感性訊息、創意、直覺、溫柔", "情緒不成熟、逃避、創意受阻、敏感過度"),
        ("Knight", "聖杯騎士", "浪漫、邀請、理想、追隨內心", "情緒化、不切實際、失望、操弄魅力"),
        ("Queen", "聖杯皇后", "同理、直覺、關懷、情感成熟", "情緒依賴、界線模糊、自我忽略、不安全感"),
        ("King", "聖杯國王", "情緒穩定、慈悲、外交、平衡", "情緒操控、壓抑、冷漠、喜怒無常"),
    ),
    "swords": (
        ("Ace", "寶劍一", "清晰、真相、新想法、突破", "混亂、誤判、溝通不清、真相受阻"),
        ("Two", "寶劍二", "僵局、艱難選擇、權衡、封閉", "資訊浮現、猶豫加劇、焦慮、被迫選擇"),
        ("Three", "寶劍三", "心痛、分離、悲傷、真相刺痛", "療癒、寬恕、釋放痛苦、復原緩慢"),
        ("Four", "寶劍四", "休息、恢復、沉思、暫停", "倦怠、停不下來、恢復不足、重新行動"),
        ("Five", "寶劍五", "衝突、勝負心、不惜代價、敵意", "和解、放下爭端、悔意、舊怨未解"),
        ("Six", "寶劍六", "過渡、離開困境、療癒旅程、前行", "卡在過去、抗拒轉變、行程受阻、未解問題"),
        ("Seven", "寶劍七", "策略、隱瞞、單獨行動、變通", "坦白、策略失敗、自我欺騙、被揭露"),
        ("Eight", "寶劍八", "受困、限制、自我懷疑、無力感", "解放、新視角、重新掌控、仍有恐懼"),
        ("Nine", "寶劍九", "焦慮、失眠、恐懼、反覆思慮", "逐步釋懷、尋求幫助、深層焦慮、希望恢復"),
        ("Ten", "寶劍十", "痛苦結束、觸底、背叛、終局", "復原、避免終結、殘留傷痛、重新站起"),
        ("Page", "寶劍侍者", "求知、警覺、新想法、坦率", "流言、言語傷人、計畫草率、資訊混亂"),
        ("Knight", "寶劍騎士", "果斷、雄心、直接、快速推進", "侵略、衝動、缺乏方向、言行魯莽"),
        ("Queen", "寶劍皇后", "獨立、清醒、界線、誠實", "冷酷、尖銳、偏見、孤立"),
        ("King", "寶劍國王", "理性、權威、真理、策略", "濫權、殘酷、操控、判斷失衡"),
    ),
    "pentacles": (
        ("Ace", "錢幣一", "物質機會、穩固開端、繁榮、實現", "錯失機會、規劃不良、匱乏感、不穩"),
        ("Two", "錢幣二", "平衡、彈性、多工、資源調度", "失衡、過度承擔、混亂、優先順序不清"),
        ("Three", "錢幣三", "合作、技藝、學習、共同建造", "配合不良、品質不足、缺乏團隊、各做各的"),
        ("Four", "錢幣四", "安全、保存、控制、穩固", "放手、吝嗇、害怕損失、過度控制"),
        ("Five", "錢幣五", "匱乏、孤立、財務壓力、困境", "復原、獲得援助、困境改善、重建安全"),
        ("Six", "錢幣六", "給予、接受、慷慨、公平交換", "附帶條件、不平等、債務、權力失衡"),
        ("Seven", "錢幣七", "耐心、長期投入、評估、等待收成", "缺乏成果、急躁、投入失衡、重新評估"),
        ("Eight", "錢幣八", "勤練、專注、技術、持續改進", "敷衍、完美主義、缺乏進步、方向錯置"),
        ("Nine", "錢幣九", "獨立、成果、舒適、自給自足", "依賴、表面成功、過度消費、自我價值不穩"),
        ("Ten", "錢幣十", "傳承、家庭基礎、長期穩定、富足", "家族衝突、短期思維、財務不穩、傳承中斷"),
        ("Page", "錢幣侍者", "學習、務實機會、目標、踏實起步", "拖延、缺乏進度、不切實際、錯失學習"),
        ("Knight", "錢幣騎士", "可靠、耐心、勤勉、例行推進", "停滯、固執、乏味、過勞"),
        ("Queen", "錢幣皇后", "務實照顧、安定、富足、生活能力", "工作生活失衡、自我忽略、物質焦慮、控制"),
        ("King", "錢幣國王", "穩健、富足、管理、長期成功", "貪婪、固執、物質至上、管理失當"),
    ),
}


TAROT_CARDS: tuple[TarotCard, ...] = tuple(
    TarotCard(
        id=f"major_{index:02d}", name=name, name_zh=name_zh,
        arcana="major", suit=None, rank=rank,
        upright=_words(upright), reversed=_words(reversed),
    )
    for index, (name, name_zh, rank, upright, reversed) in enumerate(_MAJORS)
) + tuple(
    TarotCard(
        id=f"{suit}_{index:02d}", name=f"{rank} of {suit.title()}",
        name_zh=name_zh, arcana="minor", suit=suit, rank=rank,
        upright=_words(upright), reversed=_words(reversed),
    )
    for suit, cards in _MINORS.items()
    for index, (rank, name_zh, upright, reversed) in enumerate(cards, 1)
)


@dataclass(frozen=True, slots=True)
class SpreadPosition:
    name: str
    description: str


@dataclass(frozen=True, slots=True)
class TarotSpread:
    id: str
    name: str
    positions: tuple[SpreadPosition, ...]
    layout: str


def _positions(*items: tuple[str, str]) -> tuple[SpreadPosition, ...]:
    return tuple(SpreadPosition(*item) for item in items)


TAROT_SPREADS = {
    "daily": TarotSpread("daily", "每日一張", _positions(("今日主題", "今天可留意的主要能量或課題")), "[1]"),
    "single": TarotSpread("single", "單張指引", _positions(("單張訊息", "針對問題提供一個象徵性提示")), "[1]"),
    "three": TarotSpread(
        "three", "過去・現在・未來",
        _positions(
            ("過去", "形成目前狀況的背景"),
            ("現在", "目前的核心狀況"),
            ("未來", "沿目前方向可能形成的趨勢"),
        ),
        "[1] ─── [2] ─── [3]",
    ),
    "relationship": TarotSpread(
        "relationship", "六張關係牌陣",
        _positions(
            ("自己", "自己目前在關係中的狀態"),
            ("對方", "對方目前在關係中的狀態"),
            ("自己的看法", "自己如何理解這段關係"),
            ("對方的看法", "對方如何理解這段關係"),
            ("關係核心", "目前連結的核心動力"),
            ("可能發展", "沿目前方向可能出現的趨勢"),
        ),
        "[1]     [2]\n[3]     [4]\n   [5]\n   [6]",
    ),
    "celtic": TarotSpread(
        "celtic", "凱爾特十字",
        _positions(
            ("現況核心", "問題目前的核心情勢"),
            ("交叉影響", "阻力、張力或交互作用"),
            ("目標與意識", "有意識的目標或理想"),
            ("根基與潛在因素", "深層基礎與未明說的影響"),
            ("近期過去", "正在淡出的近期影響"),
            ("近期未來", "即將靠近的影響"),
            ("自我位置", "自己如何處於此情勢"),
            ("環境與他人", "外部環境及他人的影響"),
            ("希望與恐懼", "期待與擔憂交會之處"),
            ("可能結果", "若維持目前方向的可能結果"),
        ),
        "      [3]\n[5] [1/2] [6]\n      [4]      [10]\n               [9]\n               [8]\n               [7]",
    ),
}


@dataclass(slots=True)
class DrawnTarot:
    card: TarotCard
    reversed: bool


@dataclass(slots=True)
class TarotSession:
    owner_id: int
    spread: TarotSpread
    question: str | None
    use_reversals: bool
    major_only: bool
    rng: random.Random = field(default_factory=random.Random)
    deck: list[TarotCard] = field(default_factory=list)
    drawn: list[DrawnTarot] = field(default_factory=list)
    started: bool = False
    completed: bool = False

    def __post_init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.deck = [
            card for card in TAROT_CARDS if not self.major_only or card.arcana == "major"
        ]
        if len(self.spread.positions) > len(self.deck):
            raise ValueError("牌陣需要的牌數超過目前牌組。")
        self.rng.shuffle(self.deck)
        self.drawn = []
        self.started = False
        self.completed = False

    def shuffle(self) -> None:
        if self.started:
            raise ValueError("抽出第一張後不能重新洗牌；請重新開始整局。")
        self.rng.shuffle(self.deck)

    def cut(self) -> None:
        if self.started:
            raise ValueError("抽出第一張後不能切牌。")
        if len(self.deck) > 1:
            point = self.rng.randrange(1, len(self.deck))
            self.deck = self.deck[point:] + self.deck[:point]

    def begin(self) -> None:
        self.started = True

    def draw(self) -> DrawnTarot:
        if not self.started:
            raise ValueError("請先按「開始抽牌」。")
        if self.completed:
            raise ValueError("這個牌陣已完成。")
        result = DrawnTarot(
            self.deck.pop(), self.use_reversals and bool(self.rng.getrandbits(1))
        )
        self.drawn.append(result)
        self.completed = len(self.drawn) == len(self.spread.positions)
        return result
