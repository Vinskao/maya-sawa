"""Every schedule of the site in one list: where it runs, when, with which model, and how we know that it ran.

The board (services/schedule_board.py, docs/SCHEDULE_BOARD.md) is made from this list. tests/automation/test_schedule_board.py
fails when a loop, a routine file or a GitHub schedule of this repository is missing here. The list is for the owner only.
"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

TAIPEI, NEW_YORK = ZoneInfo("Asia/Taipei"), ZoneInfo("America/New_York")
WEEKDAYS = (0, 1, 2, 3, 4)
DAY_ZH, DAY_EN = "一二三四五六日", ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class At:
    """At these times, on these weekdays (none: every day) or on one day of the month."""
    times: tuple[str, ...]
    days: tuple[int, ...] = ()
    month_day: int | None = None
    zone: ZoneInfo = TAIPEI
    grace: timedelta = timedelta(minutes=90)

    def last_due(self, now: datetime) -> datetime:
        local = now.astimezone(self.zone)
        for back in range(40):
            day = (local - timedelta(days=back)).date()
            if (self.days and day.weekday() not in self.days) or (self.month_day and day.day != self.month_day):
                continue
            for clock in sorted(self.times, reverse=True):
                at = datetime.combine(day, time.fromisoformat(clock), self.zone)
                if at <= now:
                    return at.astimezone(timezone.utc)
        raise ValueError("No such day")

    def late(self, last: datetime, now: datetime) -> bool:
        return last < self.last_due(now - self.grace)

    def words(self, now: datetime) -> tuple[str, str]:
        shown = sorted({datetime.combine(now.astimezone(self.zone).date(), time.fromisoformat(clock), self.zone)
                        .astimezone(TAIPEI).strftime("%H:%M") for clock in self.times})
        clocks_zh, clocks_en = "、".join(shown), ", ".join(shown)
        if self.month_day:
            return f"每月 {self.month_day} 日 {clocks_zh}", f"Day {self.month_day} of the month, {clocks_en}"
        if not self.days:
            return f"每天 {clocks_zh}", f"Daily {clocks_en}"
        first, last = self.days[0], self.days[-1]
        if len(self.days) == 1:
            return f"每週{DAY_ZH[first]} {clocks_zh}", f"{DAY_EN[first]} {clocks_en}"
        return f"週{DAY_ZH[first]}至週{DAY_ZH[last]} {clocks_zh}", f"{DAY_EN[first]}–{DAY_EN[last]} {clocks_en}"


@dataclass(frozen=True)
class Every:
    """Again after this long, around the clock."""
    gap: timedelta
    grace: timedelta | None = None

    def late(self, last: datetime, now: datetime) -> bool:
        return now - last > self.gap + (self.grace or max(timedelta(minutes=45), self.gap / 2))

    def words(self, now: datetime) -> tuple[str, str]:
        minutes = int(self.gap.total_seconds() // 60)
        if minutes == 1:
            return "每分鐘", "Every minute"
        if minutes < 60:
            return f"每 {minutes} 分鐘", f"Every {minutes} minutes"
        hours = minutes // 60
        return (f"每 {hours} 小時", f"Every {hours} hours") if hours > 1 else ("每小時", "Every hour")


@dataclass(frozen=True)
class Schedule:
    id: str
    place: str                       # claude | chatgpt | codex | github | server | muse
    name: tuple[str, str]
    when: At | Every
    model: str = ""                  # as written in the schedule; empty: no AI
    titles: tuple[str, ...] = ()     # a usage report or a notification that begins with one of these is a run
    workflow: tuple[str, str] | None = None  # repository and file, for GitHub
    routine: str = ""                # file in routines/
    reports: str = "always"          # always | output (only when it made something) | never


SONNET, OPUS, TERRA, FOLLOWS = "Sonnet", "Opus", "GPT-6.1 Terra", "conversation"
SITE, MAYA = "Vinskao/ty-multiverse", "Vinskao/maya-sawa"
LONG = timedelta(hours=4)
GITHUB_GRACE = timedelta(hours=14)   # GitHub starts a scheduled job hours late on a busy day


def _care(project: str, day: int, routine: str = "") -> Schedule:
    return Schedule(f"care-{project}", "claude", (f"每月維護：{project}", f"Monthly upkeep: {project}"), At(("01:00",), month_day=day, grace=LONG),
                    OPUS, (f"每週維護｜{project}", f"每週維護 {project}"), routine=routine)


def _every(hours: float = 0, minutes: float = 0) -> Every:
    return Every(timedelta(hours=hours, minutes=minutes))


SCHEDULES: tuple[Schedule, ...] = (
    Schedule("analysis-us", "claude", ("美股與總經分析", "U.S. and macro analysis"), At(("07:30",), (1, 2, 3, 4, 5)), SONNET, ("市場 AI 分析｜美股與總經", "美股與總經"), routine="market-us-macro-sonnet"),
    Schedule("reading-review", "claude", ("每日精讀：審核", "Daily reading: review"), At(("09:00",)), SONNET, routine="maya-daily-review"),
    Schedule("reading-fallback", "claude", ("每日精讀：備援撰稿", "Daily reading: backup writer"), At(("10:10",)), SONNET, routine="maya-daily-fallback"),
    Schedule("peer-comparison", "claude", ("同業比較", "Peer comparison"), At(("15:40",)), SONNET, ("同業比較",), routine="peer-comparison"),
    Schedule("annual-claims", "claude", ("年報主張萃取", "Claims from annual reports"), At(("19:30",)), SONNET, ("年報主張萃取",), routine="benchmark-claim-extraction"),
    Schedule("report-review", "claude", ("市場報告：審核主張", "Market reports: claim review"), At(("20:30",)), SONNET, ("市場報告｜",)),
    Schedule("analysis-tw", "claude", ("台股收盤分析", "Taiwan closing analysis"), At(("21:15",), WEEKDAYS), SONNET, ("市場 AI 分析｜台股收盤後", "台股收盤後"), routine="market-taiwan-sonnet"),
    Schedule("weekly-article", "claude", ("每週技術文章", "Weekly technical article"), At(("09:00",), (0,), grace=LONG), SONNET, routine="weekly-tech-article"),
    Schedule("opportunity-review", "claude", ("機會池：審核提案", "Opportunities: proposal review"), At(("20:30",), (6,)), SONNET, ("AI 機會池", "機會池審核")),
    Schedule("diary", "claude", ("日記敘事", "Diary narratives"), At(("23:30",), month_day=22, grace=LONG), SONNET, ("日記敘事",)),
    _care("ty-multiverse-frontend", 14, "weekly-maintenance-frontend"),
    _care("ty-multiverse-backend", 15, "weekly-maintenance-backend"),
    _care("maya-sawa", 15, "weekly-maintenance-maya-sawa"),
    _care("ty-multiverse-gateway", 21),
    _care("ty-multiverse-consumer", 21),

    Schedule("reading-draft", "chatgpt", ("每日精讀：草稿", "Daily reading: draft"), At(("08:30",)), TERRA),
    Schedule("report-claims", "chatgpt", ("市場報告：萃取主張", "Market reports: claims"), At(("20:00",)), TERRA, reports="never"),
    Schedule("opportunity-draft", "chatgpt", ("機會池：每週提案", "Opportunities: weekly proposals"), At(("20:00",), (6,)), TERRA, reports="output"),

    Schedule("skills-sync", "codex", ("公開技能清單同步", "Public skill list"), At(("02:10",), (5,)), FOLLOWS, reports="never"),
    Schedule("macro-chain", "codex", ("總經邏輯鏈更新", "Macro logic chain"), At(("03:15",), (5,)), "gpt-5.4", reports="never"),
    Schedule("skills-audit", "codex", ("技能稽核", "Skills audit"), At(("03:30",), (6,)), "gpt-5.4", reports="never"),
    Schedule("job-applications", "codex", ("已同意職缺投遞", "Approved job applications"), At(("03:00",), (0,)), FOLLOWS, reports="never"),
    Schedule("about-update", "codex", ("履歷現職更新", "Résumé update"), At(("04:00",), (0,)), FOLLOWS, reports="never"),
    Schedule("race-model", "codex", ("跑步完賽預測校準", "Race prediction calibration"), At(("08:00",), (0,)), FOLLOWS, reports="never"),
    Schedule("loop-care", "codex", ("排程維護", "Schedule upkeep"), At(("10:00",), (0,)), FOLLOWS, reports="never"),

    Schedule("ai-visibility", "muse", ("AI 曝光檢視", "AI search visibility"), Every(timedelta(days=7)), "Muse", reports="output"),

    Schedule("feature-wall-check", "github", ("功能牆逐格檢查", "Feature wall check"), At(("07:17",), grace=GITHUB_GRACE), workflow=(SITE, "feature-wall-check.yml")),
    Schedule("page-check", "github", ("全站頁面檢查", "Page check"), At(("07:37",), grace=GITHUB_GRACE), workflow=(SITE, "page-check.yml")),
    Schedule("language-check", "github", ("中英文檢查", "Language check"), At(("07:47",), grace=GITHUB_GRACE), workflow=(SITE, "language-check.yml")),
    Schedule("run-films", "github", ("跑步影片製作", "Run films"), Every(timedelta(minutes=10), GITHUB_GRACE), workflow=(SITE, "run-films.yml")),
    Schedule("smoke", "github", ("正式站冒煙檢查", "Live smoke check"), Every(timedelta(hours=3), GITHUB_GRACE), workflow=(MAYA, "smoke.yml")),

    Schedule("news-tw", "server", ("台股盤前重點", "Taiwan morning digest"), At(("08:00",), WEEKDAYS), "Gemini"),
    Schedule("news-us", "server", ("美股盤前重點", "U.S. morning digest"), At(("08:00",), zone=NEW_YORK), "Gemini"),
    Schedule("price-targets", "server", ("目標價", "Price targets"), At(("08:30",))),
    Schedule("company-ranking", "server", ("價值與 CP 值排行", "Value ranking"), At(("08:50",))),
    Schedule("conferences", "server", ("法說會", "Investor conferences"), At(("07:05", "19:05"))),
    Schedule("institutions", "server", ("三大法人", "Institutional totals"), At(("17:45",))),
    Schedule("price-history", "server", ("個股日線", "Daily stock prices"), At(("18:20", "21:00"))),
    Schedule("futures-history", "server", ("期貨日線", "Daily futures prices"), At(("08:00", "18:30"))),
    Schedule("share-cards", "server", ("資料卡", "Data cards"), At(("06:00", "17:00", "21:00"))),
    Schedule("notice-digest", "server", ("晚間工作回報", "Evening work report"), At(("22:40",))),
    Schedule("macro", "server", ("總經指標", "Macro series"), _every(hours=6)),
    Schedule("macro-releases", "server", ("總經數據公布監看", "Macro release watch"), _every(minutes=1), "Gemini"),
    Schedule("prices-backup", "server", ("備援報價", "Backup prices"), _every(minutes=2)),
    Schedule("fundamentals", "server", ("官方基本面", "Official fundamentals"), _every(minutes=15)),
    Schedule("disclosures", "server", ("財報與重大訊息", "Filings and disclosures"), _every(minutes=20)),
    Schedule("insider-transfers", "server", ("內部人轉讓申報", "Insider transfers"), _every(hours=4)),
    Schedule("sec-financials", "server", ("美國財報", "U.S. financials"), _every(hours=6)),
    Schedule("japan-releases", "server", ("日本財報速報", "Japan earnings releases"), _every(hours=3)),
    Schedule("japan-annual", "server", ("日本年報", "Japan annual reports"), _every(hours=24)),
    Schedule("japan-summaries", "server", ("日本財報摘要", "Japan financial summaries"), _every(hours=24)),
    Schedule("korea-financials", "server", ("韓國財報", "Korea financials"), _every(hours=12)),
    Schedule("annual-reports", "server", ("供應鏈年報收集", "Supply-chain annual reports"), _every(hours=24)),
    Schedule("channel-posts", "server", ("頻道貼文", "Channel posts"), _every(hours=24)),
    Schedule("timestamps", "server", ("分析時間戳", "Analysis timestamps"), _every(hours=1)),
    Schedule("member-assets", "server", ("會員資產日結", "Member asset totals"), _every(minutes=30)),
    Schedule("social-metrics", "server", ("社群數據", "Social metrics"), _every(hours=6)),
    Schedule("social-posts", "server", ("社群發文", "Social posts"), _every(minutes=10)),
    Schedule("youtube", "server", ("YouTube 上傳", "YouTube uploads"), _every(hours=1)),
    Schedule("line", "server", ("LINE 官方帳號", "LINE account"), _every(minutes=10)),
    Schedule("reading-mail", "server", ("精讀電子報", "Reading by mail"), _every(minutes=5)),
    Schedule("job-mail", "server", ("職缺信件", "Job mail"), _every(minutes=15)),
    Schedule("cluster-watch", "server", ("主機監看", "Cluster watch"), _every(minutes=5), reports="never"),
)
BY_ID = {one.id: one for one in SCHEDULES}

# Loops that keep something fresh by the second or work off a queue. The page that uses them shows their state.
NOT_SCHEDULES = {
    "services/ibkr_market.py": "live quotes", "services/shioaji_market.py": "live quotes", "services/binance_market.py": "live quotes",
    "services/binance_account.py": "live balance", "services/blog_worker.py": "queue", "services/film_wake.py": "starts the run-films job early",
    "services/market_fundamentals.py:_finmind_worker": "queue",
    "main.py:_market_audio_worker_loop": "queue, a failure tells the owner at once",
    "services/social_publish_queue.py": "off, replaced by services/social", "core/services/scheduler.py": "off, articles are written to the database",
}


def from_title(title: str) -> Schedule | None:
    """The schedule that sent this usage report or notification."""
    title = title.strip()
    return next((one for one in SCHEDULES for start in one.titles if title.startswith(start)), None)
