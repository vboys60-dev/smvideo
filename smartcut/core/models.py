"""smartcut 資料契約（PLAN 第 2 節）。

這個檔案是所有平行任務共用的契約，Wave 0 凍結。修改規則：
- 任何欄位、型別、預設值、enum 值的變更，都要寫進 ``docs/contracts-changelog.md``，
  由協調者合併並遞增 ``CONTRACT_VERSION``。
- 會改變專案檔（Project）結構的變更，另外遞增 ``PROJECT_SCHEMA_VERSION``，
  並在 ``project_io.migrate()`` 加上遷移步驟。

共同約定（細節見 ``docs/contracts.md``）：
- 所有時間一律用**整數毫秒**，欄位以 ``_ms`` 結尾；區間是半開區間 ``[start_ms, end_ms)``。
- 所有 ID 都是穩定字串（格式見各模型的說明），重新分析時盡量沿用舊 ID。
- 時間戳記（``*_at``）一律是含時區的 ISO 8601 字串，例如 ``2026-12-24T10:03:00+08:00``。
- 模型禁止未知欄位（``extra="forbid"``）；序列化一律使用欄位別名（例如 ``OverlapInfo.with``）。
- 預設值已依 PLAN 第 11 節 Q1–Q14 的「預設」設定（使用者已確認照預設）。
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, model_validator

CONTRACT_VERSION = "5.0.0"
"""資料契約版本（semver）。契約有任何變更就遞增，記錄在 docs/contracts-changelog.md。"""

PROJECT_SCHEMA = "smartcut/project"
PROJECT_SCHEMA_VERSION = 1
"""專案檔結構版本（Project.version）。結構變更時遞增，並由 project_io.migrate() 遷移。"""

Ms = NonNegativeInt
"""非負整數毫秒。"""

NodeId = str
"""大綱節點 ID：主軸 ``A01``、單元 ``U01``、細項 ``U01-01``。"""


class Model(BaseModel):
    """所有契約模型的基底：禁止未知欄位、以別名序列化、可用欄位名稱或別名建構。"""

    model_config = ConfigDict(
        extra="forbid",
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
        validate_assignment=True,
    )


# ---------------------------------------------------------------------------
# 2.1 共用型別
# ---------------------------------------------------------------------------


class Span(Model):
    """時間區間（半開區間 ``[start_ms, end_ms)``，``end_ms >= start_ms``）。"""

    start_ms: Ms
    end_ms: Ms

    @model_validator(mode="after")
    def _check_order(self) -> "Span":
        if self.end_ms < self.start_ms:
            raise ValueError(f"end_ms ({self.end_ms}) < start_ms ({self.start_ms})")
        return self

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


class TimeRange(Span):
    """大綱上的時間區間。``raw`` 是原文片段，例如 ``"00:00:38--00:01:52"``；使用者新增時為 null。

    起點大於終點的原文不會建成 TimeRange，解析器改記 ``RANGE_INVERTED`` 警告。
    """

    raw: str | None = None


class SourceLocKind(StrEnum):
    PARAGRAPH = "paragraph"
    TABLE_CELL = "table_cell"
    TEXTBOX = "textbox"


class SourceLoc(Model):
    """docx 中的來源位置。``block_index`` 是 ``iter_blocks()`` 產出的 Block 流水號（從 0 起）。"""

    kind: SourceLocKind
    block_index: NonNegativeInt
    table: NonNegativeInt | None = None
    row: NonNegativeInt | None = None
    col: NonNegativeInt | None = None


class ParseWarningCode(StrEnum):
    TIME_UNPARSED = "TIME_UNPARSED"
    RANGE_INVERTED = "RANGE_INVERTED"
    RANGE_OUT_OF_VIDEO = "RANGE_OUT_OF_VIDEO"
    UNIT_DUPLICATE = "UNIT_DUPLICATE"
    UNIT_MISSING = "UNIT_MISSING"
    ITEM_NO_TIME = "ITEM_NO_TIME"
    AXIS_UNIT_UNKNOWN = "AXIS_UNIT_UNKNOWN"
    AXIS_UNIT_TIME_MISMATCH = "AXIS_UNIT_TIME_MISMATCH"
    LONE_TIME_TOKEN = "LONE_TIME_TOKEN"


class ParseWarning(Model):
    code: ParseWarningCode
    message: str
    raw: str = ""
    loc: SourceLoc | None = None


# ---------------------------------------------------------------------------
# 2.2 大綱樹 OutlineTree
# ---------------------------------------------------------------------------


class OutlineSource(Model):
    path: str
    sha1: str
    parsed_at: str


class CourseInfo(Model):
    """課程名稱與日期，例如「小法課程｜學習心智圖大綱」「2026 年 12 月 21 日｜拜師座談」。"""

    title: str | None = None
    date_text: str | None = None
    date_iso: str | None = None  # "2026-12-21"


class Item(Model):
    """細項。ID 格式 ``U01-01``（單元編號-細項編號，各兩位數）。"""

    id: NodeId
    no: NonNegativeInt
    title: str
    desc: str = ""
    ranges: list[TimeRange] = Field(default_factory=list)
    student_note: str | None = None  # 「學生版編註」的內文（不含［］與前綴）
    raw: str = ""
    loc: SourceLoc | None = None
    edited: bool = False


class Unit(Model):
    """單元。ID 格式 ``U01``。``range`` 是單元標題上的時間範圍。"""

    id: NodeId
    no: NonNegativeInt
    title: str
    range: TimeRange | None = None
    core: str | None = None  # 「單元核心：……」
    items: list[Item] = Field(default_factory=list)
    raw: str = ""
    loc: SourceLoc | None = None
    edited: bool = False


class Axis(Model):
    """學習主軸。ID 格式 ``A01``。``ranges`` 依原文順序；串接時由規劃器依時間排序。"""

    id: NodeId
    no: NonNegativeInt
    title: str
    unit_nos: list[NonNegativeInt] = Field(default_factory=list)
    ranges: list[TimeRange] = Field(default_factory=list)
    raw: str = ""
    loc: SourceLoc | None = None
    edited: bool = False


class ReviewNote(Model):
    """「原稿複查」中記錄的時間疑點。"""

    text: str
    ranges: list[TimeRange] = Field(default_factory=list)
    unit_no: NonNegativeInt | None = None
    item_no: NonNegativeInt | None = None


class OutlineIssueKind(StrEnum):
    OVERLAP = "overlap"
    GAP = "gap"
    AXIS_MISMATCH = "axis_mismatch"


class OutlineIssue(Model):
    """大綱本身的重疊／空檔／主軸不一致（驗收 2）。ID 格式 ``O001``。"""

    id: str
    kind: OutlineIssueKind
    span: Span
    refs: list[NodeId] = Field(default_factory=list)
    message: str


class OutlineTree(Model):
    parser_version: str
    source: OutlineSource
    course: CourseInfo = Field(default_factory=CourseInfo)
    axes: list[Axis] = Field(default_factory=list)
    units: list[Unit] = Field(default_factory=list)
    review_notes: list[ReviewNote] = Field(default_factory=list)
    outline_issues: list[OutlineIssue] = Field(default_factory=list)
    warnings: list[ParseWarning] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 2.3 字幕句 Cue（不存進專案檔）
# ---------------------------------------------------------------------------


class Cue(Model):
    """一則字幕。ID 格式 ``C0001``（依讀入順序，從 1 起，至少 4 位數）。

    ``text`` 保留原文；多行字幕以 ``\\n`` 串接。錯字修正的 ``char_start/char_end`` 指向這個字串。
    重新計時後的輸出 cue 沿用來源 cue 的 ``id``；標題字軌的 cue 使用 ``T`` 開頭的 ID。
    """

    id: str
    srt_index: int
    start_ms: Ms
    end_ms: Ms
    text: str

    @model_validator(mode="after")
    def _check_order(self) -> "Cue":
        if self.end_ms < self.start_ms:
            raise ValueError(f"cue {self.id}: end_ms < start_ms")
        return self


class SentenceGroup(Model):
    """時間重疊的 cue 才合併成一組；首尾相接各自成組。每組作為「句子邊界」。"""

    start_ms: Ms
    end_ms: Ms
    cue_ids: list[str]


# ---------------------------------------------------------------------------
# 2.4 剪輯清單 Cutlist
# ---------------------------------------------------------------------------


class Flag(StrEnum):
    PENDING_REVIEW = "PENDING_REVIEW"  # 待確認
    OVERLAP_TRIMMED = "OVERLAP_TRIMMED"  # 重疊已分配
    STUDENT_NOTE = "STUDENT_NOTE"  # 學生版編註
    MISMATCH_SUSPECT = "MISMATCH_SUSPECT"  # 疑似內容不符
    NO_CUES = "NO_CUES"  # 範圍內沒有字幕
    OUT_OF_UNIT_RANGE = "OUT_OF_UNIT_RANGE"  # 細項時間超出單元範圍
    MID_CUE_MANUAL = "MID_CUE_MANUAL"  # 使用者手動切在句子中間
    COPY_LEADIN_SPEECH = "COPY_LEADIN_SPEECH"  # copy 模式起點帶到前一句
    ORPHAN = "ORPHAN"  # 重新分析後對應的大綱節點已不存在（v1.0.0 新增）


class MatchVerdict(StrEnum):
    MATCH = "match"
    UNKNOWN = "unknown"
    MISMATCH_SUSPECT = "mismatch_suspect"


class MatchMethod(StrEnum):
    HEURISTIC = "heuristic"
    LLM = "llm"
    USER = "user"


class MatchResult(Model):
    verdict: MatchVerdict = MatchVerdict.UNKNOWN
    score: float | None = None
    method: MatchMethod = MatchMethod.HEURISTIC
    evidence: str = ""
    evidence_cue_ids: list[str] = Field(default_factory=list)
    suggestion_id: str | None = None


class OverlapSide(StrEnum):
    SELF = "self"
    OTHER = "other"


class OverlapInfo(Model):
    """重疊處理紀錄。``with`` 是另一段的 Segment ID（Python 端欄位名 ``with_``）。

    ``original`` 是吸附後、裁切前的重疊區；``boundary_ms`` 是兩段的共用邊界；
    ``assigned`` 表示重疊區內的句子判給哪一邊（``self`` = 本段）。
    """

    with_: str = Field(alias="with")
    original: Span
    boundary_ms: Ms
    assigned: OverlapSide


class Segment(Model):
    """內容段：大綱細項的每段時間範圍（沒有細項時用單元範圍）。ID 格式 ``S0001``。

    實際生效的範圍 = ``user ?? snapped``（見 ``effective``）。
    ``cue_ids`` 是範圍內第一句與最後一句的 cue ID；範圍內沒有字幕時為 null。
    """

    id: str
    unit_id: NodeId
    item_id: NodeId | None = None
    axis_ids: list[NodeId] = Field(default_factory=list)
    range_index: NonNegativeInt = 0  # 對應 Item.ranges（或 Unit.range）中的第幾段
    outline: Span
    snapped: Span
    user: Span | None = None
    cue_ids: tuple[str, str] | None = None
    flags: list[Flag] = Field(default_factory=list)
    match: MatchResult = Field(default_factory=MatchResult)
    overlap: list[OverlapInfo] = Field(default_factory=list)
    note: str = ""
    locked: bool = False  # 使用者改過，重新分析時不覆蓋

    @property
    def effective(self) -> Span:
        return self.user if self.user is not None else self.snapped


class GapDecision(StrEnum):
    PENDING = "pending"
    MERGE_PREV = "merge_prev"
    MERGE_NEXT = "merge_next"
    DELETE = "delete"
    STANDALONE = "standalone"


class Gap(Model):
    """大綱沒涵蓋、而且含有字幕的區間。ID 格式 ``G001``。"""

    id: str
    span: Span
    cue_ids: list[str] = Field(default_factory=list)
    text: str = ""
    prev_seg: str | None = None
    next_seg: str | None = None
    decision: GapDecision = GapDecision.PENDING


class RemovalKind(StrEnum):
    SILENCE = "silence"
    RESTART = "restart"  # 口誤重來
    REPEAT = "repeat"  # 重複
    OFFTOPIC = "offtopic"  # 離題、等待、設備調整
    MANUAL = "manual"


class RemovalSource(StrEnum):
    SILENCEDETECT = "silencedetect"
    HEURISTIC = "heuristic"
    LLM = "llm"
    USER = "user"


class Decision(StrEnum):
    """刪除候選的決定。``pending`` 時依 ``Settings.heuristics.unreviewed_policy`` 處理。"""

    PENDING = "pending"
    APPLY = "apply"
    REJECT = "reject"


class Removal(Model):
    """精簡版的刪除候選。ID 格式 ``R0001``。"""

    id: str
    kind: RemovalKind
    span: Span
    cue_ids: list[str] = Field(default_factory=list)
    removed_text: str = ""
    reason: str
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source: RemovalSource
    decision: Decision = Decision.PENDING


class IssueSeverity(StrEnum):
    INFO = "info"
    WARN = "warn"
    PENDING = "pending"  # 待確認，計入 GUI 頂列的「待確認」數量


class Issue(Model):
    """剪輯清單層級的問題。ID 格式 ``I001``。``code`` 建議值見 docs/contracts.md。"""

    id: str
    severity: IssueSeverity
    code: str
    message: str
    refs: list[str] = Field(default_factory=list)


class Cutlist(Model):
    generator_version: str
    generated_at: str
    params_hash: str
    segments: list[Segment] = Field(default_factory=list)
    gaps: list[Gap] = Field(default_factory=list)
    removals: list[Removal] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 2.5 設定 Settings
# ---------------------------------------------------------------------------


class SnapSettings(Model):
    pre_pad_ms: Ms = 300
    post_pad_ms: Ms = 500
    min_cue_keep_ms: Ms = 300  # 重新計時後短於此長度的 cue 捨棄
    snap_drag: bool = True  # GUI 拖曳時吸附到句子邊界


class SilenceSettings(Model):
    """silencedetect 參數。也作為 ``detect_silence``／``scan_audio`` 的 silence_params。"""

    noise_db: float = -35.0
    min_dur_ms: Ms = 2000
    keep_ms: Ms = 500  # 刪除時保留的呼吸空間（前後各一半）


class TitleLevel(StrEnum):
    COURSE = "course"  # 課程名稱＋日期（只在影片開頭）
    AXIS = "axis"
    UNIT = "unit"
    ITEM = "item"


class TitleMode(StrEnum):
    PERSIST = "persist"  # 整段持續顯示
    FIRST_N = "first_n"  # 只在段落開始時顯示 N 秒


class TitleTrackSettings(Model):
    # Q12：預設 單元＋細項、只在段落開始顯示 5 秒
    levels: list[TitleLevel] = Field(default_factory=lambda: [TitleLevel.UNIT, TitleLevel.ITEM])
    mode: TitleMode = TitleMode.FIRST_N
    first_n_ms: Ms = 5000


class HighlightSettings(Model):
    # Q10：目標 7 分鐘，範圍 5–10 分鐘；候選池約為目標的 1.5 倍
    target_ms: Ms = 420_000
    min_ms: Ms = 300_000
    max_ms: Ms = 600_000
    pool_factor: float = Field(default=1.5, gt=0)


class PolicyAction(StrEnum):
    APPLY = "apply"  # 未審核時套用（刪除）
    KEEP = "keep"  # 未審核時保留


class UnreviewedPolicy(Model):
    """未審核（decision=pending）項目在精簡版中的處理（Q3、Q4）。

    ``gap`` 只影響精簡版；章節短片一律不納入未決定的空檔（Q3）。
    """

    silence: PolicyAction = PolicyAction.APPLY
    restart: PolicyAction = PolicyAction.KEEP
    repeat: PolicyAction = PolicyAction.KEEP
    offtopic: PolicyAction = PolicyAction.KEEP
    gap: PolicyAction = PolicyAction.KEEP


DEFAULT_OFFTOPIC_KEYWORDS: tuple[str, ...] = (
    "開燈",
    "關燈",
    "麥克風",
    "聽得到",
    "聽得見",
    "有沒有聲音",
    "等一下",
    "稍等",
    "投影",
    "電腦",
    "測試",
    "喂",
)


class HeuristicsSettings(Model):
    offtopic_keywords: list[str] = Field(default_factory=lambda: list(DEFAULT_OFFTOPIC_KEYWORDS))
    repeat_sim: float = Field(default=0.6, ge=0.0, le=1.0)  # bigram Jaccard 門檻
    repeat_window_ms: Ms = 15_000
    restart_max_gap_ms: Ms = 3000  # 口誤重來：相鄰兩句間隔上限（v1.0.0 新增，PLAN 4.2 的 3 秒）
    unreviewed_policy: UnreviewedPolicy = Field(default_factory=UnreviewedPolicy)


class VideoEncoder(StrEnum):
    AUTO = "auto"  # videotoolbox 可用就用，失敗退回 libx264
    H264_VIDEOTOOLBOX = "h264_videotoolbox"
    LIBX264 = "libx264"


class EncodeSettings(Model):
    video_encoder: VideoEncoder = VideoEncoder.AUTO
    vt_bitrate: str = "auto"  # "auto" = 約等於來源位元率；或 "8M" 這類 ffmpeg 字串
    x264_crf: int = Field(default=20, ge=0, le=51)
    x264_preset: str = "veryfast"
    audio_bitrate: str = "192k"
    # Q5：copy 模式下「刪除無法生效」的比例超過此值時，GUI 建議改重新編碼
    copy_ineffective_warn_ratio: float = Field(default=0.10, ge=0.0, le=1.0)


class LlmSettings(Model):
    """路徑 C（Claude API）與路徑 D（訂閱版 CLI）設定。兩者都預設停用，需要手動開啟（Q7）。"""

    api_enabled: bool = False
    model: str = "claude-opus-5-6"
    effort: Literal["low", "medium", "high"] = "medium"
    # 路徑 D（v2.4.0 新增）。None 表示沿用偵測到的工具預設值；實際呼叫前一律經 local_cli.resolve_choice 驗證。
    cli_enabled: bool = False
    cli_tool: str | None = None
    cli_model: str | None = None
    cli_effort: str | None = None


class Settings(Model):
    snap: SnapSettings = Field(default_factory=SnapSettings)
    silence: SilenceSettings = Field(default_factory=SilenceSettings)
    title_track: TitleTrackSettings = Field(default_factory=TitleTrackSettings)
    highlights: HighlightSettings = Field(default_factory=HighlightSettings)
    heuristics: HeuristicsSettings = Field(default_factory=HeuristicsSettings)
    encode: EncodeSettings = Field(default_factory=EncodeSettings)
    llm: LlmSettings = Field(default_factory=LlmSettings)


# ---------------------------------------------------------------------------
# 2.5 專案檔 Project 的其餘部分
# ---------------------------------------------------------------------------


class Product(StrEnum):
    UNIT_CLIPS = "unit_clips"
    AXIS_CLIPS = "axis_clips"
    CONDENSED = "condensed"
    HIGHLIGHTS = "highlights"


class EncodeMode(StrEnum):
    COPY = "copy"
    REENCODE = "reencode"


class VideoInput(Model):
    path: str
    rel_path: str | None = None  # 相對於專案檔所在資料夾
    size: NonNegativeInt | None = None
    mtime_ns: NonNegativeInt | None = None
    fingerprint: str | None = None  # 檔案大小＋mtime＋前後各 1MB 的 sha1


class SrtInput(Model):
    path: str
    rel_path: str | None = None
    sha1: str | None = None
    encoding: str | None = None  # read_srt 偵測到的編碼，例如 "utf-8-sig"、"cp950"


class OutlineInput(Model):
    path: str
    rel_path: str | None = None
    sha1: str | None = None


class Inputs(Model):
    video: VideoInput
    srt: SrtInput
    outline: OutlineInput


class MediaInfo(Model):
    """ffprobe 結果（``probe()`` 的回傳值，也存在 Project.media）。"""

    duration_ms: Ms
    fps_num: NonNegativeInt
    fps_den: NonNegativeInt = 1
    vfr: bool = False
    width: NonNegativeInt
    height: NonNegativeInt
    vcodec: str
    acodec: str | None = None  # 沒有音軌時為 null
    audio_rate: NonNegativeInt | None = None
    audio_channels: NonNegativeInt | None = None  # v1.0.0 新增
    bitrate: NonNegativeInt | None = None  # 整體位元率 bit/s
    format_name: str | None = None  # ffprobe format_name，例如 "mov,mp4,m4a,3gp,3g2,mj2"（v1.0.0 新增）
    gop_max_ms: Ms | None = None  # 關鍵影格掃描後才有
    gop_median_ms: Ms | None = None


class Selections(Model):
    """各輸出要包含哪些大綱節點。key 是節點 ID；**不在表內的節點視為 true（包含）**。

    勾選以細項為最小單位；單元或主軸的值是整體開關（false 時其下全部排除）。
    精華另以 ``HighlightCandidate.selected`` 決定片段，``highlights`` 只用來過濾候選範圍。
    """

    unit_clips: dict[NodeId, bool] = Field(default_factory=dict)
    axis_clips: dict[NodeId, bool] = Field(default_factory=dict)
    condensed: dict[NodeId, bool] = Field(default_factory=dict)
    highlights: dict[NodeId, bool] = Field(default_factory=dict)


class CandidateSource(StrEnum):
    HEURISTIC = "heuristic"
    LLM = "llm"
    USER = "user"


class HighlightCandidate(Model):
    """精華候選片段。ID 格式 ``H001``。實際生效範圍 = ``user ?? span``。"""

    id: str
    unit_id: NodeId
    item_id: NodeId | None = None
    span: Span
    user: Span | None = None
    cue_ids: tuple[str, str]
    score: float = 0.0
    reason: str = ""
    source: CandidateSource = CandidateSource.HEURISTIC
    selected: bool = False

    @property
    def effective(self) -> Span:
        return self.user if self.user is not None else self.span


class HighlightsState(Model):
    candidates: list[HighlightCandidate] = Field(default_factory=list)
    order: list[str] = Field(default_factory=list)  # 精華的串接順序（候選 ID）；未列入者依時間排在後面


class TypoSource(StrEnum):
    DICT = "dict"
    OUTLINE_NEAR = "outline_near"
    LLM = "llm"


class TypoDecision(StrEnum):
    PENDING = "pending"
    FIXED = "fixed"
    IGNORED = "ignored"


class TypoCandidate(Model):
    """錯字候選。ID 格式 ``T001``。只有 ``decision=fixed`` 而且 ``fixed_text`` 不是 null 時，
    輸出時才會把 ``original`` 換成 ``fixed_text``；其他情況一律保留原字（需求 6.2）。

    ``char_start/char_end`` 是 ``Cue.text`` 中的字元位置（Python str 索引，半開區間）。
    """

    id: str
    cue_id: str
    char_start: NonNegativeInt
    char_end: NonNegativeInt
    original: str
    suggestion: str | None = None
    reason: str = ""
    source: TypoSource
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    decision: TypoDecision = TypoDecision.PENDING
    fixed_text: str | None = None

    @model_validator(mode="after")
    def _check(self) -> "TypoCandidate":
        if self.char_end < self.char_start:
            raise ValueError("char_end < char_start")
        return self


class StudentMode(StrEnum):
    MARK = "mark"  # 只標記（預設）
    CUT = "cut"  # 學生版剪掉
    PER_ITEM = "per_item"  # 逐一決定


class StudentItemChoice(StrEnum):
    KEEP = "keep"
    CUT = "cut"


class StudentSettings(Model):
    mode: StudentMode = StudentMode.MARK
    per_item: dict[NodeId, StudentItemChoice] = Field(default_factory=dict)  # 未列入者視為 keep
    # Q6：剪掉模式另外輸出一套到此子資料夾，不取代一般版
    variant_subdir: str = "學生版"


class ProductOutput(Model):
    enabled: bool = True
    encode: EncodeMode = EncodeMode.COPY


def _default_products() -> dict[Product, ProductOutput]:
    return {
        Product.UNIT_CLIPS: ProductOutput(enabled=True, encode=EncodeMode.COPY),
        Product.AXIS_CLIPS: ProductOutput(enabled=True, encode=EncodeMode.COPY),
        # Q5：精簡版依需求維持 copy
        Product.CONDENSED: ProductOutput(enabled=True, encode=EncodeMode.COPY),
        Product.HIGHLIGHTS: ProductOutput(enabled=True, encode=EncodeMode.REENCODE),
    }


class Outputs(Model):
    products: dict[Product, ProductOutput] = Field(default_factory=_default_products)
    student_variant: bool = False  # 是否另外輸出學生版（StudentSettings.mode 為 cut/per_item 時由 GUI 設為 true）
    sidecar_srt: Literal[True] = True  # 外掛 SRT 一定要有（使用者決定不把字軌封裝進 mp4，影片一律 mp4、只含影音）
    ass: bool = False
    srt_bom: bool = False  # 依剪映匯入實測（T02/T50）調整
    srt_crlf: bool = True
    use_subdirs: bool = True  # Q9：分 單元／主軸／學生版 子資料夾
    filename_overrides: dict[str, str] = Field(default_factory=dict)  # render_key -> 檔名主幹（不含副檔名）

    @model_validator(mode="after")
    def _fill_products(self) -> "Outputs":
        """補齊缺少的成品並依 Product 的固定順序排列。"""
        if list(self.products) != list(Product):
            defaults = _default_products()
            ordered = {p: self.products.get(p, defaults[p]) for p in Product}
            object.__setattr__(self, "products", ordered)
        return self


class SuggestionTask(StrEnum):
    MATCH = "match"
    TYPO = "typo"
    DISFLUENCY = "disfluency"
    HIGHLIGHT = "highlight"


class SuggestionSource(StrEnum):
    LLM = "llm"
    HEURISTIC = "heuristic"


class SuggestionStatus(StrEnum):
    OPEN = "open"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class Suggestion(Model):
    """LLM／啟發式建議，接受前不生效。ID 格式 ``SG001``。``payload`` 依 task 而異，見 docs/contracts.md。"""

    id: str
    task: SuggestionTask
    target_id: str
    payload: dict[str, Any] = Field(default_factory=dict)
    evidence_cue_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    source: SuggestionSource
    status: SuggestionStatus = SuggestionStatus.OPEN


class ReviewState(Model):
    """「未經確認不得輸出」：輸出前重新計算 hash，與 confirmed_hash 不一致就要求重新確認。"""

    confirmed_at: str | None = None
    confirmed_hash: str | None = None


# ---------------------------------------------------------------------------
# 2.6 輸出規劃 RenderSpec / RenderResult
# ---------------------------------------------------------------------------


class PieceLabels(Model):
    """片段所屬的大綱節點。精簡版中的空檔片段 ``unit_id`` 為 null。"""

    axis_id: NodeId | None = None
    unit_id: NodeId | None = None
    item_id: NodeId | None = None


class Piece(Model):
    src_start_ms: Ms  # 規劃的切點（copy 模式已調整到關鍵影格）
    src_end_ms: Ms
    planned_start_ms: Ms  # 調整前、吸附後的起點
    labels: PieceLabels = Field(default_factory=PieceLabels)
    origin_ids: list[str] = Field(default_factory=list)  # Segment／Gap／HighlightCandidate ID

    @model_validator(mode="after")
    def _check(self) -> "Piece":
        if self.src_end_ms < self.src_start_ms:
            raise ValueError("src_end_ms < src_start_ms")
        return self


class SubtitleSpec(Model):
    sidecar_srt: bool = True
    ass: bool = False
    title_levels: list[TitleLevel] = Field(default_factory=lambda: [TitleLevel.UNIT, TitleLevel.ITEM])
    title_mode: TitleMode = TitleMode.FIRST_N
    first_n_ms: Ms = 5000


class RenderSpec(Model):
    """一支輸出影片的規劃。``key`` 格式：``unit:U01``、``axis:A03``、``condensed``、``highlights``；
    學生版另加 ``:student`` 後綴（例如 ``unit:U08:student``）。"""

    key: str
    product: Product
    student: bool = False
    display_title: str
    filename_stem: str
    subdir: str = ""  # 相對於 output_dir；"" 表示最上層
    encode: EncodeMode
    pieces: list[Piece] = Field(default_factory=list)
    expected_duration_ms: Ms = 0
    est_seconds: float | None = None
    subtitle: SubtitleSpec = Field(default_factory=SubtitleSpec)
    warnings: list[str] = Field(default_factory=list)
    removal_count: NonNegativeInt = 0  # 這支輸出規劃要刪掉的區間數（v2.2.0 新增）
    copy_ineffective_count: NonNegativeInt = 0  # copy 模式下因關鍵影格而沒有生效的刪除數（v2.2.0 新增）


class FileKind(StrEnum):
    VIDEO = "video"
    TITLE_SRT = "title_srt"
    SPEECH_SRT = "speech_srt"
    ASS = "ass"
    CHAPTERS = "chapters"
    REPORT = "report"
    CUTLIST_JSON = "cutlist_json"
    CUTLIST_CSV = "cutlist_csv"


class OutputFile(Model):
    path: str
    kind: FileKind
    size: NonNegativeInt = 0


class MeasuredPiece(Model):
    """渲染後實測的片段對應：來源 ``[src_start_ms, src_end_ms)`` → 輸出 ``out_offset_ms`` 起、長 ``out_dur_ms``。

    ``labels`` 由渲染器從 Piece 帶過來，供標題字軌與章節使用（v1.0.0 新增）。

    填法（T11 retime 與 T13 標題／章節依此計算，見 ``docs/spike-ffmpeg.md`` 第 10 節）：
    ``src_start_ms`` = 片段實際起點 s_i（copy 是關鍵影格，重新編碼是對齊後的影格）；
    ``out_offset_ms`` = O_i + Δ_i，O_i 是前面各段實測 ``format.duration`` 的總和（不可用規劃長度推算），
    Δ_i 是片段的視訊 start_time；``out_dur_ms`` = D_i − Δ_i。
    一個 Piece 若橫跨多個單元／細項，渲染器要依剪輯清單的段落邊界把 MeasuredPiece 再細分成多筆（只分對應關係，不切影片），
    每筆帶正確的 labels，再交給 ``build_title_cues`` 與 ``build_chapters``。
    """

    src_start_ms: Ms
    src_end_ms: Ms
    out_offset_ms: Ms
    out_dur_ms: Ms
    labels: PieceLabels = Field(default_factory=PieceLabels)


class RenderStatus(StrEnum):
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RenderResult(Model):
    key: str
    status: RenderStatus
    files: list[OutputFile] = Field(default_factory=list)
    measured: list[MeasuredPiece] = Field(default_factory=list)
    duration_ms: Ms = 0
    duration_error_ms: int = 0  # 實際長度 − expected_duration_ms（可為負）
    encoder: str | None = None  # "copy"、"h264_videotoolbox"、"libx264"
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    finished_at: str | None = None


# ---------------------------------------------------------------------------
# 2.5 Project（專案檔根物件）
# ---------------------------------------------------------------------------


class Project(Model):
    schema_: Literal["smartcut/project"] = Field(default=PROJECT_SCHEMA, alias="schema")
    version: int = PROJECT_SCHEMA_VERSION
    app_version: str
    id: str  # uuid4 字串
    name: str
    created_at: str
    updated_at: str
    inputs: Inputs
    output_dir: str
    media: MediaInfo | None = None
    settings: Settings = Field(default_factory=Settings)
    outline: OutlineTree | None = None
    cutlist: Cutlist | None = None
    reanalyze_needed: bool = False  # 大綱或分析參數改過、cutlist 還沒重建；分析成功才清除，true 時不能確認（v3.2.0 新增）
    selections: Selections = Field(default_factory=Selections)
    highlights: HighlightsState = Field(default_factory=HighlightsState)
    typos: list[TypoCandidate] = Field(default_factory=list)
    student: StudentSettings = Field(default_factory=StudentSettings)
    outputs: Outputs = Field(default_factory=Outputs)
    suggestions: list[Suggestion] = Field(default_factory=list)
    review: ReviewState = Field(default_factory=ReviewState)
    last_render: list[RenderResult] = Field(default_factory=list)
    ui: dict[str, Any] = Field(default_factory=dict)  # 純介面狀態，不影響輸出、不計入確認 hash（v1.0.0 新增）


# ---------------------------------------------------------------------------
# 2.7 背景工作 Job
# ---------------------------------------------------------------------------


class JobKind(StrEnum):
    ANALYZE = "analyze"
    RENDER = "render"
    PEAKS = "peaks"
    LLM = "llm"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobChild(Model):
    key: str
    status: JobStatus = JobStatus.QUEUED
    progress: float = Field(default=0.0, ge=0.0, le=1.0)
    eta_s: float | None = None


class Job(Model):
    id: str
    kind: JobKind
    status: JobStatus = JobStatus.QUEUED
    progress: float = Field(default=0.0, ge=0.0, le=1.0)
    eta_s: float | None = None
    message: str = ""
    children: list[JobChild] = Field(default_factory=list)
    error: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    result: dict[str, Any] | None = None  # 完成後的摘要（例如 ImportReport、RenderResult 清單）（v1.0.0 新增）


# ---------------------------------------------------------------------------
# API／模組之間的輔助契約（v1.0.0 新增；PLAN 第 2 節沒有列出，但多個任務共用）
# ---------------------------------------------------------------------------


class ProjectWarningCode(StrEnum):
    INPUT_MISSING = "INPUT_MISSING"  # 絕對路徑與相對路徑都找不到
    INPUT_RELOCATED = "INPUT_RELOCATED"  # 改用相對路徑找到
    INPUT_CHANGED = "INPUT_CHANGED"  # sha1／指紋與專案記錄不同
    MIGRATED = "MIGRATED"  # 舊版專案檔已遷移
    OUTLINE_SOURCE_CHANGED = "OUTLINE_SOURCE_CHANGED"  # docx 已變更，但有使用者修改（edited）


class ProjectWarning(Model):
    """``load_project`` 回傳的警告。"""

    code: ProjectWarningCode
    message: str
    path: str | None = None


class RecentEntry(Model):
    path: str  # 專案檔路徑
    name: str
    opened_at: str


class BinaryInfo(Model):
    path: str | None = None
    version: str | None = None
    ok: bool = False


class EnvReport(Model):
    """``env_report()`` 與 ``GET /api/env`` 的回傳值。"""

    ffmpeg: BinaryInfo = Field(default_factory=BinaryInfo)
    ffprobe: BinaryInfo = Field(default_factory=BinaryInfo)
    encoders: dict[str, bool] = Field(default_factory=dict)  # {"h264_videotoolbox":…, "libx264":…, "aac":…}
    videotoolbox_ok: bool = False  # 實際試跑 1 秒成功
    platform: str = ""
    python: str = ""
    llm_sdk_installed: bool = False
    llm_key_present: bool = False
    install_hint: str | None = None  # 缺少 ffmpeg 時的安裝說明（繁體中文）
    can_reveal: bool = False  # 可以「在 Finder 顯示」（只有 macOS；v2.2.0 新增，由伺服器填入）


class ProductEstimate(Model):
    count: NonNegativeInt = 0  # 影片支數
    total_ms: Ms = 0


LengthEstimates = dict[Product, ProductEstimate]
"""``estimate_lengths()`` 的回傳值，也出現在每個 PATCH 回應的 ``estimates``。"""


class LlmTask(StrEnum):
    """LLM 匯出／匯入的任務名稱（CLI ``--task``）。對應的 SuggestionTask 見 docs/contracts.md。"""

    MATCH = "match"
    TYPOS = "typos"
    DISFLUENCY = "disfluency"
    HIGHLIGHTS = "highlights"


class RejectedItem(Model):
    index: int  # 在匯入檔中的位置（從 0 起）；CSV 時為資料列號（從 1 起，不含標題列）
    id: str | None = None
    field: str | None = None
    reason: str


class ImportReport(Model):
    """LLM 結果匯入報告。``accepted`` 是通過驗證、狀態為 open 的 Suggestion；由呼叫端加入 Project。"""

    task: LlmTask
    total: NonNegativeInt = 0
    accepted: list[Suggestion] = Field(default_factory=list)
    rejected: list[RejectedItem] = Field(default_factory=list)
    skipped_locked: list[str] = Field(default_factory=list)  # 目標已 locked 而略過的 ID
    undetermined: list[RejectedItem] = Field(default_factory=list)  # 「未判斷」：模型拒答、截斷、格式不符等（v2.1.0 新增）


class FieldChange(Model):
    id: str
    field: str
    old: Any = None
    new: Any = None


class DiffReport(Model):
    """CSV 匯回的差異報告。"""

    changed: list[FieldChange] = Field(default_factory=list)
    rejected: list[RejectedItem] = Field(default_factory=list)
    unknown_ids: list[str] = Field(default_factory=list)
    applied: bool = False  # dry-run 時為 false


# --- PATCH／POST 請求本文（docs/api.md）。只套用請求中「有出現」的欄位（model_fields_set）。---


class OutlineNodePatch(Model):
    title: str | None = None
    ranges: list[TimeRange] | None = None  # 細項、主軸
    range: TimeRange | None = None  # 單元
    core: str | None = None
    desc: str | None = None
    student_note: str | None = None
    unit_nos: list[NonNegativeInt] | None = None  # 主軸


class SegmentPatch(Model):
    user: Span | None = None  # 明確送 null = 清除手動調整
    locked: bool | None = None
    note: str | None = None
    verdict: MatchVerdict | None = None  # 使用者標記「已確認」時送 match（method 變 user）


class GapPatch(Model):
    decision: GapDecision


class RemovalPatch(Model):
    decision: Decision | None = None
    span: Span | None = None
    reason: str | None = None


class RemovalCreate(Model):
    span: Span
    reason: str = "手動刪除"
    kind: Literal[RemovalKind.MANUAL] = RemovalKind.MANUAL
    decision: Decision = Decision.APPLY


class HighlightPatch(Model):
    selected: bool | None = None
    user: Span | None = None


class TypoPatch(Model):
    decision: TypoDecision
    fixed_text: str | None = None
    add_to_dict: bool = False  # 加入錯字詞庫 typo_dict.tsv


class NewProjectRequest(Model):
    """``POST /api/project/new``。``output_dir`` 為 null 時用 ``paths.default_output_dir(video)``。"""

    video: str
    srt: str
    outline: str
    output_dir: str | None = None
    name: str | None = None  # null 時用課程名稱或影片檔名
    discard_unsaved: bool = False  # 為 true 時跳過切換前的自動存檔


class OpenProjectRequest(Model):
    path: str
    discard_unsaved: bool = False  # 為 true 時跳過切換前的自動存檔


class ProjectOpened(Model):
    """``POST /api/project/new``、``POST /api/project/open`` 的回應。"""

    path: str  # 專案檔路徑
    project: Project
    warnings: list[ProjectWarning] = Field(default_factory=list)


class SavedResponse(Model):
    path: str
    saved_at: str


class PickRequest(Model):
    kind: Literal["video", "srt", "docx", "dir", "project"]
    start_dir: str | None = None


class PathResponse(Model):
    path: str | None = None  # 使用者取消時為 null


class AnalyzeRequest(Model):
    keep_edits: bool = True  # true：沿用舊 cutlist 合併（locked 與使用者決定不變）


class RenderRequest(Model):
    keys: list[str] | None = None  # null：輸出全部已啟用的成品


class ConfirmRequest(Model):
    hash: str


class OrderRequest(Model):
    order: list[str]


class PendingCounts(Model):
    issues: NonNegativeInt = 0  # severity=pending 的 Issue
    gaps: NonNegativeInt = 0  # decision=pending 的 Gap
    removals: NonNegativeInt = 0  # decision=pending 的 Removal（不含靜音）
    typos: NonNegativeInt = 0  # decision=pending 的 TypoCandidate
    suggestions: NonNegativeInt = 0  # status=open 的 Suggestion
    mid_cue_manual: NonNegativeInt = 0


class ReviewStatus(Model):
    """``GET /api/review``、``POST /api/confirm`` 的回應。"""

    current_hash: str
    confirmed_hash: str | None = None
    confirmed_at: str | None = None
    up_to_date: bool = False  # current_hash == confirmed_hash
    pending: PendingCounts = Field(default_factory=PendingCounts)


class EditResponse(Model):
    """所有 PATCH／PUT／POST 編輯端點的回應：更新後的物件與受影響的長度預估。"""

    item: Any = None
    estimates: LengthEstimates = Field(default_factory=dict)
    reanalyze_needed: bool = False  # 例如改了靜音參數，需要重跑分析才會生效


class SegmentEditOp(Model):
    kind: Literal["segment"] = "segment"
    target_id: str
    patch: SegmentPatch


class GapEditOp(Model):
    kind: Literal["gap"] = "gap"
    target_id: str
    patch: GapPatch


class RemovalEditOp(Model):
    kind: Literal["removal"] = "removal"
    target_id: str
    patch: RemovalPatch


class RemovalAddOp(Model):
    kind: Literal["removal_add"] = "removal_add"
    create: RemovalCreate


EditOp = Annotated[
    Union[SegmentEditOp, GapEditOp, RemovalEditOp, RemovalAddOp],
    Field(discriminator="kind"),
]
"""``cutlist.apply_edit(cutlist, op)`` 的操作。"""

