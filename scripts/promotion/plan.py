"""Finite Korean copy and four fixed weeks. No application or model imports."""

from datetime import date, datetime, time, timedelta
from hashlib import sha256
import json
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")
HANDLE = "fyi.tree_of_wishes"

INVITATIONS = (
    "오늘 마음에 남은 작은 바람이 있나요? 소원 나무에 한 줄로 달아 보세요. 이름 없이도 쓸 수 있는 공개 게시판이에요.",
    "꼭 큰 꿈일 필요는 없어요. 이번 주에 이루고 싶은 일 하나를 떠올리고, 소원 나무에 기한을 정해 적어 보세요.",
    "잠깐 쉬어 가고 싶은 날엔 소원 나무를 거닐어 보세요. 가만히 읽기만 해도 좋아요.",
)
FICTION = (
    "이번 주말엔 알람 없이 푹 자고 싶다.",
    "다음 보름달이 뜰 때까지 망원경 없이 별자리 하나를 찾아보고 싶다.",
    "이번 달 안에 직접 구운 식빵으로 아침을 먹을 수 있으면 좋겠다.",
)
SEASONS = {
    "봄": ("새잎이 돋는 계절", "꽃이 핀 길을 걷고 싶은 계절"),
    "여름": ("나무 그늘이 반가운 계절", "해 질 녘 산책이 기다려지는 계절"),
    "가을": ("나뭇잎이 물드는 계절", "바스락거리는 낙엽 소리가 반가운 계절"),
    "겨울": ("두 손으로 찻잔을 감싸는 계절", "따뜻한 불빛이 반가운 계절"),
}
ORDER = (("invitation", 0), ("fiction", 0), ("season", 0), ("invitation", 1),
         ("fiction", 1), ("season", 1), ("invitation", 2), ("fiction", 2))


def copy_for(kind, index, month):
    if kind == "invitation":
        return INVITATIONS[index]
    if kind == "fiction":
        return f"[가상의 소원 예시]\n“{FICTION[index]}”\n\n여러분의 작은 바람도 소원 나무에 달아 보세요."
    season = ("겨울", "봄", "여름", "가을")[month % 12 // 3]
    return f"{SEASONS[season][index]}이에요. 이번 {season}이 가기 전에 이루고 싶은 소원이 있나요? 소원 나무에 적어 보세요."


def drafts(start: date):
    posts = []
    for i, (kind, index) in enumerate(ORDER):
        day = start + timedelta(days=7 * (i // 2) + 3 * (i % 2))
        at = datetime.combine(day, time(20), SEOUL)
        tag = f"th{start:%Y%m%d}p{i + 1}"
        posts.append({
            "slot": i + 1, "week": i // 2 + 1, "kind": kind,
            "opens": at.isoformat(), "closes": (at + timedelta(hours=1)).isoformat(),
            "tag": tag,
            "payload": {
                "media_type": "TEXT", "text": copy_for(kind, index, day.month),
                "link_attachment": f"https://tree-of-wishes.fyi/tree?src={tag}",
            },
        })
    return posts


def digest(data):
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(encoded.encode()).hexdigest()


def approval(plan, week):
    return digest({"account": plan["account"], "handle": plan["handle"],
                   "posts": [p for p in plan["posts"] if p["week"] == week]})


def window(post, now):
    if now < datetime.fromisoformat(post["opens"]):
        return "upcoming"
    if now >= datetime.fromisoformat(post["closes"]):
        return "closed"
    return "open"
