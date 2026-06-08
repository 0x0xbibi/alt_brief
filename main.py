import os
import json
import time
import urllib.parse
import requests
import trafilatura
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv
from ddgs import DDGS
from notion_client import Client
from deep_translator import GoogleTranslator

load_dotenv()

NOTION_TOKEN          = os.getenv("NOTION_TOKEN")
NOTION_PARENT_PAGE_ID = os.getenv("NOTION_PARENT_PAGE_ID")

KST = timezone(timedelta(hours=9))

# ────────────────────────────────────────────
# 코인별 공식 X 계정
# ────────────────────────────────────────────
COIN_X_ACCOUNTS = {
    "$TAO":   ["bittensor"],
    "$ENA":   ["ethena_labs", "leptokurtic_"],
    "$SYRUP": ["maplefinance", "syrupsid"],
    "$MON":   ["monad_xyz", "keoneHD"],
    "$ZAMA":  ["zama_fhe", "randhindi"],
    "$RAIL":  ["RAILGUN_Project"],
    "$OPN":   ["Opinionlabsxyz"],
    "$IP":    ["StoryProtocol", "storysylee"],
    "$SKY":   ["skyecosystem", "RuneKek"],
    "$LINK":  ["chainlink", "SergeyNazarov"],
    "$BP":    ["Backpack"],
    "$ZEC":   ["Zcash", "zooko"],
    "$XRP":   ["Ripple", "bgarlinghouse"],
    "$HYPE":  ["HyperliquidX"],
    "$NEAR":  ["NEARProtocol", "ilblackdragon"],
}

# 한국어 원문 사이트 (번역 스킵)
KOREAN_SITES = ["digitalasset.works"]

# 뉴스 전문 사이트 검색 쿼리 (x.com 제외)
NEWS_SITE_QUERIES = [
    'site:beincrypto.com (TAO OR ENA OR SYRUP OR MON OR ZAMA OR RAIL)',
    'site:beincrypto.com (OPN OR IP OR SKY OR LINK OR BP OR ZEC OR XRP OR HYPE OR NEAR)',
    'site:coindesk.com (TAO OR ENA OR XRP OR HYPE OR NEAR OR LINK OR ZEC)',
    'site:coindesk.com (Ethereum DeFi OR Solana DeFi)',
    'site:theblock.co (TAO OR ENA OR XRP OR HYPE OR NEAR OR LINK)',
    'site:theblock.co (Ethereum DeFi OR Solana DeFi OR SYRUP OR MON)',
    'site:digitalasset.works 알트코인',
    'site:digitalasset.works 이더리움 OR 솔라나 OR 디파이',
]

MAX_ARTICLES = 10


# ════════════════════════════════════════════
# 날짜 유틸
# ════════════════════════════════════════════

def parse_utc(date_str: str):
    """문자열 → UTC datetime. 실패 시 None."""
    if not date_str:
        return None
    try:
        clean = date_str.replace("Z", "+00:00")
        if "T" in clean:
            dt = datetime.fromisoformat(clean)
        else:
            dt = datetime.fromisoformat(clean.split(" ")[0]).replace(tzinfo=timezone.utc)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def is_within_days(date_str: str, days: int) -> bool:
    dt = parse_utc(date_str)
    if dt is None:
        return True
    return dt >= datetime.now(timezone.utc) - timedelta(days=days)


def to_kst_str(date_str: str) -> str:
    """UTC 문자열 → KST 표기 (MM/DD HH:MM KST). 실패 시 원문 앞 10자."""
    dt = parse_utc(date_str)
    if dt is None:
        return date_str[:10] if date_str else ""
    return dt.astimezone(KST).strftime("%m/%d %H:%M KST")


# ════════════════════════════════════════════
# 번역
# ════════════════════════════════════════════

def translate_to_korean(text: str) -> str:
    """Google 번역. 한국어 비율 30% 이상이면 그대로 반환."""
    if not text:
        return text
    try:
        korean_chars = sum(1 for c in text if '가' <= c <= '힣')
        if korean_chars / max(len(text), 1) > 0.3:
            return text
        max_len = 4500
        if len(text) <= max_len:
            return GoogleTranslator(source="auto", target="ko").translate(text)
        chunks = [text[i:i + max_len] for i in range(0, len(text), max_len)]
        return " ".join(GoogleTranslator(source="auto", target="ko").translate(c) for c in chunks)
    except Exception as e:
        print(f"  번역 오류: {e}")
        return text


# ════════════════════════════════════════════
# X 소셜 검색 (24시간 이내, 재시도 없음)
# ════════════════════════════════════════════

def search_x_social() -> dict[str, list[dict]]:
    """
    코인별 공식 X 계정에서 24시간 이내 포스트/리포스트 수집.
    결과 없으면 즉시 다음으로 넘어감 (재시도 없음).
    반환: { "$ENA": [{account, title, url, snippet, date_kst}], ... }
    """
    print("\n🐦 X 소셜 업데이트 검색 (24h) ...")
    social: dict[str, list[dict]] = {}
    seen_urls: set[str] = set()

    for coin, accounts in COIN_X_ACCOUNTS.items():
        coin_posts = []
        for account in accounts:
            try:
                with DDGS() as ddgs:
                    hits = list(ddgs.text(
                        f'site:x.com/{account}',
                        timelimit='d',
                        max_results=5,
                    ))
                for h in hits:
                    url = h.get("href", "")
                    if not url or "x.com" not in url or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    snippet = (h.get("body") or h.get("title") or "")[:150]
                    date_raw = h.get("date", "")
                    coin_posts.append({
                        "account":  account,
                        "title":    h.get("title", ""),
                        "url":      url,
                        "snippet":  snippet,
                        "date_kst": to_kst_str(date_raw) if date_raw else "",
                    })
            except Exception as e:
                print(f"  @{account}: 검색 실패 ({e})")
            time.sleep(1)   # 계정당 1초만

        if coin_posts:
            social[coin] = coin_posts
            print(f"  {coin}: {len(coin_posts)}건")

    print(f"  소셜 업데이트 있는 코인: {len(social)}개")
    return social


# ════════════════════════════════════════════
# 뉴스 검색 (1주 이내, x.com 제외 — 로직 유지)
# ════════════════════════════════════════════

def _ddgs_query(query: str, max_results: int = 6) -> list[dict]:
    """DuckDuckGo 뉴스 검색. 실패 시 최대 3회 재시도."""
    for attempt in range(3):
        try:
            with DDGS() as ddgs:
                return list(ddgs.news(query, max_results=max_results))
        except Exception as e:
            print(f"  시도 {attempt + 1}/3 실패: {e}")
            if attempt < 2:
                time.sleep(6 + attempt * 4)
    return []


def search_news() -> list[dict]:
    """뉴스 전문 사이트에서 1주 이내 기사 수집"""
    print("\n📰 뉴스 사이트 검색 중...")
    results = []
    seen_urls: set[str] = set()

    for query in NEWS_SITE_QUERIES:
        hits = _ddgs_query(query, max_results=6)
        passed = 0
        for h in hits:
            url = h.get("url", "")
            date_str = h.get("date", "")
            if not url or url in seen_urls:
                continue
            if not is_within_days(date_str, days=7):
                print(f"  ⏭ 날짜 제외 ({date_str[:10]}): {h.get('title','')[:40]}")
                continue
            seen_urls.add(url)
            passed += 1
            results.append({
                "title":  h.get("title", ""),
                "url":    url,
                "source": h.get("source", ""),
                "date":   date_str,
                "image":  h.get("image", ""),
                "body":   h.get("body", ""),
            })
        print(f"  ✔ {query[:55]}  → {passed}건")
        time.sleep(4)

    print(f"\n  뉴스 총 {len(results)}건 수집")
    return results


# ════════════════════════════════════════════
# 기사 크롤링 & 요약
# ════════════════════════════════════════════

def crawl_article(url: str) -> str:
    try:
        downloaded = trafilatura.fetch_url(url)
        if downloaded:
            return trafilatura.extract(downloaded, include_comments=False,
                                       include_tables=False) or ""
    except Exception:
        pass
    return ""


def extract_summary(title: str, body: str, snippet: str) -> dict:
    content = body if len(body) > 200 else snippet
    if not content:
        return {"summary": title, "points": []}
    sentences = [s.strip() for s in content.replace("\n", " ").split(".")
                 if len(s.strip()) > 20]
    summary = ". ".join(sentences[:4]) + "." if sentences else content[:300]
    points = []
    if len(sentences) > 4:
        points.append(sentences[4] + ".")
    if len(sentences) > 5:
        points.append(sentences[5] + ".")
    return {"summary": summary, "points": points}


def get_og_image(url: str) -> str:
    try:
        from html.parser import HTMLParser
        resp = requests.get(url, timeout=5, headers={"User-Agent": "Mozilla/5.0"})

        class OGParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.og_image = ""
            def handle_starttag(self, tag, attrs):
                if tag == "meta":
                    d = dict(attrs)
                    if d.get("property") == "og:image":
                        self.og_image = d.get("content", "")

        p = OGParser()
        p.feed(resp.text[:10000])
        return p.og_image
    except Exception:
        return ""


# ════════════════════════════════════════════
# BTC 시황 + 차트 이미지
# ════════════════════════════════════════════

def get_btc_data() -> dict:
    """CoinGecko 무료 API로 BTC 30일 가격 데이터 조회"""
    url = ("https://api.coingecko.com/api/v3/coins/bitcoin/market_chart"
           "?vs_currency=usd&days=30&interval=daily")
    resp = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
    resp.raise_for_status()
    data = resp.json()
    prices     = [p[1] for p in data.get("prices", [])]
    timestamps = [p[0] for p in data.get("prices", [])]
    return {"prices": prices, "timestamps": timestamps}


def make_btc_chart_url(prices: list, timestamps: list) -> str:
    """quickchart.io POST API → 단축 이미지 URL 반환"""
    labels = [
        datetime.fromtimestamp(ts / 1000, tz=KST).strftime("%m/%d")
        for ts in timestamps
    ]
    chart_cfg = {
        "type": "line",
        "data": {
            "labels": labels,
            "datasets": [{
                "label": "BTC (USD)",
                "data":  [round(p) for p in prices],
                "borderColor":     "rgb(247,147,26)",
                "backgroundColor": "rgba(247,147,26,0.08)",
                "fill":            True,
                "tension":         0.3,
                "pointRadius":     2,
            }]
        },
        "options": {
            "plugins": {
                "legend": {"display": True},
                "title":  {"display": True, "text": "BTC/USD 30일 차트 (KST)"},
            },
            "scales": {
                "y": {"ticks": {"maxTicksLimit": 6}}
            }
        }
    }
    try:
        resp = requests.post(
            "https://quickchart.io/chart/create",
            json={"chart": chart_cfg, "width": 800, "height": 350,
                  "backgroundColor": "white"},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json().get("url", "")
    except Exception as e:
        print(f"  차트 생성 실패: {e}")
        # fallback: GET URL (긴 URL)
        return "https://quickchart.io/chart?c=" + urllib.parse.quote(
            json.dumps(chart_cfg), safe=""
        )


def get_btc_summary_and_chart() -> tuple[str, str]:
    """(3줄 요약 텍스트, 차트 이미지 URL) 반환"""
    try:
        data       = get_btc_data()
        prices     = data["prices"]
        timestamps = data["timestamps"]

        if len(prices) < 7:
            return "BTC 가격 데이터를 불러오지 못했습니다.", ""

        current  = prices[-1]
        prev     = prices[-2]
        ma7      = sum(prices[-7:])  / 7
        ma30     = sum(prices[-30:]) / 30 if len(prices) >= 30 else sum(prices) / len(prices)

        change_pct = (current - prev) / prev * 100
        direction  = "▲" if change_pct >= 0 else "▼"
        trend7     = "위" if current > ma7  else "아래"
        trend30    = "위" if current > ma30 else "아래"

        as_of = datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")

        summary = "\n".join([
            f"기준시각: {as_of}",
            f"현재가: ${current:,.0f}  ({direction} {abs(change_pct):.2f}% 전일 대비)",
            f"7일 이동평균: ${ma7:,.0f}  — 현재가는 7MA {trend7}",
            f"30일 이동평균: ${ma30:,.0f}  — 현재가는 30MA {trend30}",
        ])

        chart_url = make_btc_chart_url(prices, timestamps)
        return summary, chart_url

    except Exception as e:
        return f"BTC 데이터 조회 실패: {e}", ""


# ════════════════════════════════════════════
# 노션 블록 빌더
# ════════════════════════════════════════════

def _text_block(content: str, block_type: str = "paragraph", color: str = "default") -> dict:
    rt = [{"type": "text", "text": {"content": content},
           "annotations": {"color": color}}]
    return {"object": "block", "type": block_type, block_type: {"rich_text": rt}}


def _link_block(content: str, url: str, block_type: str = "heading_3") -> dict:
    rt = [{"type": "text", "text": {"content": content, "link": {"url": url}}}]
    return {"object": "block", "type": block_type, block_type: {"rich_text": rt}}


def _divider() -> dict:
    return {"object": "block", "type": "divider", "divider": {}}


def _image_block(url: str) -> dict:
    return {"object": "block", "type": "image",
            "image": {"type": "external", "external": {"url": url}}}


def build_notion_blocks(social: dict, articles: list[dict],
                        btc_summary: str, btc_chart_url: str) -> list[dict]:
    blocks = []
    today = datetime.now(KST).strftime("%Y년 %m월 %d일")

    # ── 헤더
    blocks.append(_text_block(f"📰 {today} 알트코인 뉴스 브리핑", "heading_2"))
    blocks.append(_divider())

    # ── 섹션 1: 소셜 업데이트 (x.com)
    blocks.append(_text_block("📣  소셜 업데이트 (x.com)  — 24시간 이내", "heading_2"))
    if social:
        for coin, posts in social.items():
            blocks.append(_text_block(coin, "heading_3"))
            for post in posts:
                summary_line = translate_to_korean(post["snippet"])
                time_tag = f"[{post['date_kst']}]  " if post.get("date_kst") else ""
                blocks.append({
                    "object": "block",
                    "type": "bulleted_list_item",
                    "bulleted_list_item": {
                        "rich_text": [
                            {"type": "text",
                             "text": {"content": f"{time_tag}{summary_line}  "}},
                            {"type": "text",
                             "text": {"content": "🔗 원문",
                                      "link": {"url": post["url"]}}},
                        ]
                    }
                })
            time.sleep(0.3)
    else:
        blocks.append(_text_block("24시간 이내 X 업데이트 없음", "paragraph", "gray"))

    blocks.append(_divider())

    # ── 섹션 2: 뉴스 기사
    blocks.append(_text_block("🗞️  알트코인 뉴스", "heading_2"))
    if articles:
        for i, article in enumerate(articles, 1):
            if article.get("image_url"):
                blocks.append(_image_block(article["image_url"]))
            blocks.append(_link_block(f"{i}. {article['title']}", article["url"], "heading_3"))
            if article.get("summary"):
                blocks.append(_text_block(article["summary"]))
            for point in article.get("points", []):
                if point:
                    blocks.append({
                        "object": "block",
                        "type": "bulleted_list_item",
                        "bulleted_list_item": {
                            "rich_text": [{"type": "text",
                                           "text": {"content": f"✅ {point}"}}]
                        }
                    })
            source_text = (f"📌 출처: {article.get('source', '')}"
                           f"  |  {article.get('date', '')[:10]}")
            blocks.append(_text_block(source_text, "paragraph", "gray"))
            blocks.append(_divider())
    else:
        blocks.append(_text_block("오늘 수집된 뉴스 기사가 없습니다.", "paragraph", "gray"))
        blocks.append(_divider())

    # ── 섹션 3: BTC 시황
    blocks.append(_text_block("₿  BTC 시황", "heading_2"))
    blocks.append(_text_block(btc_summary))
    if btc_chart_url:
        blocks.append(_image_block(btc_chart_url))
    blocks.append(_divider())

    return blocks


# ════════════════════════════════════════════
# 노션 페이지 생성
# ════════════════════════════════════════════

def create_notion_page(social: dict, articles: list[dict],
                       btc_summary: str, btc_chart_url: str):
    print("\n📝 노션 페이지 생성 중...")
    notion = Client(auth=NOTION_TOKEN)
    today = datetime.now(KST).strftime("%Y-%m-%d")
    title = f"🪙 알트코인 뉴스 브리핑 {today}"

    all_blocks = build_notion_blocks(social, articles, btc_summary, btc_chart_url)

    # 노션 API: 한 번에 최대 100블록 → 초과 시 append
    page = notion.pages.create(
        parent={"page_id": NOTION_PARENT_PAGE_ID},
        properties={"title": {"title": [{"type": "text",
                                         "text": {"content": title}}]}},
        children=all_blocks[:100],
    )
    remaining = all_blocks[100:]
    while remaining:
        notion.blocks.children.append(page["id"], children=remaining[:100])
        remaining = remaining[100:]

    print(f"  ✅ 완료: {title}  (총 {len(all_blocks)}블록)")


# ════════════════════════════════════════════
# 메인
# ════════════════════════════════════════════

def main():
    print("=" * 50)
    print("  알트코인 뉴스 브리핑 시작")
    print(f"  실행 시각: {datetime.now(KST).strftime('%Y-%m-%d %H:%M KST')}")
    print("=" * 50)

    # 1. X 소셜 업데이트 (24시간, 재시도 없음)
    social = search_x_social()

    # 2. 뉴스 기사 (1주 이내)
    raw_news = search_news()
    selected = raw_news[:MAX_ARTICLES]
    articles = []

    print(f"\n✍️  기사 처리 중... ({len(selected)}건)")
    for i, item in enumerate(selected, 1):
        print(f"\n  [{i}/{len(selected)}] {item['title'][:60]}...")
        body      = crawl_article(item["url"])
        image_url = item.get("image") or get_og_image(item["url"])
        result    = extract_summary(item["title"], body, item.get("body", ""))

        is_korean_site = any(site in item["url"] for site in KOREAN_SITES)
        if is_korean_site:
            print("    ✅ 한국어 원문 — 번역 스킵")
            title_ko   = item["title"]
            summary_ko = result["summary"]
            points_ko  = result["points"]
        else:
            print("    🌐 번역 중...")
            title_ko   = translate_to_korean(item["title"])
            summary_ko = translate_to_korean(result["summary"])
            points_ko  = [translate_to_korean(p) for p in result["points"]]
            time.sleep(1)

        articles.append({
            "title":     title_ko,
            "url":       item["url"],
            "source":    item["source"],
            "date":      item["date"],
            "image_url": image_url,
            "summary":   summary_ko,
            "points":    points_ko,
        })
        time.sleep(1)

    # 3. BTC 시황 + 차트
    print("\n₿  BTC 시황 조회 중...")
    btc_summary, btc_chart_url = get_btc_summary_and_chart()
    print(f"  {btc_summary.splitlines()[1] if btc_summary else ''}")

    # 4. 노션 페이지 생성
    create_notion_page(social, articles, btc_summary, btc_chart_url)

    print("\n" + "=" * 50)
    print("  완료! 노션에서 확인해보세요.")
    print("=" * 50)


if __name__ == "__main__":
    main()
