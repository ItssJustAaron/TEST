import json
import re
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

DEALER_URL = "https://www.donedeal.ie/dealer/james-delaney-caravans-ltd"
STOCK_FILE = Path("stock.json")


def load_existing():
    if STOCK_FILE.exists():
        try:
            return json.loads(STOCK_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"updatedAt": "", "count": 0, "caravans": []}


def parse_price(text: str) -> int:
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else 0


def parse_berth(text: str) -> int:
    m = re.search(r"\b([2-6])\s*[- ]?berth\b", text, re.I)
    return int(m.group(1)) if m else 4


def parse_year(text: str) -> int:
    m = re.search(r"\b(20[0-2]\d)\b", text)
    return int(m.group(1)) if m else 2018


def parse_layout(text: str) -> str:
    t = text.lower()
    if "island bed" in t:
        return "Island Bed"
    if "fixed bed" in t or "fixed double" in t:
        return "Fixed Bed"
    if "bunk" in t:
        return "Bunk Beds"
    if "twin axle" in t:
        return "Twin Axle"
    return "End Bathroom"


def parse_spec(pattern: str, text: str, default: str = "On Request") -> str:
    m = re.search(pattern, text, re.I)
    return m.group(1).strip() if m else default


def detect_make(title: str) -> str:
    for brand in ["Swift", "Bailey", "Elddis", "Coachman", "Adria", "Compass", "Lunar", "Sprite"]:
        if brand.lower() in title.lower():
            return brand
    return title.split()[0] if title else "Touring"


def scrape():
    existing_data = load_existing()
    existing_by_url = {
        c["donedealUrl"]: c for c in existing_data.get("caravans", []) if c.get("donedealUrl")
    }
    manual_items = [
        c for c in existing_data.get("caravans", []) if c.get("source") == "manual"
    ]

    scraped_list = []
    seen_urls = set()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1440, "height": 900},
        )
        page = context.new_page()

        page_num = 1
        while page_num <= 8:
            url = f"{DEALER_URL}?start={(page_num - 1) * 10}" if page_num > 1 else DEALER_URL
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)

            try:
                btn = page.locator("button:has-text('Accept'), button:has-text('AGREE')").first
                if btn.is_visible(timeout=1500):
                    btn.click()
            except Exception:
                pass

            anchors = page.locator("a[href*='/caravans-for-sale/']").all()
            found = 0
            for a in anchors:
                href = a.get_attribute("href") or ""
                if not href.startswith("http"):
                    href = f"https://www.donedeal.ie{href}"
                clean = href.split("?")[0]
                if clean.endswith("/43375132") or clean in seen_urls:
                    continue
                if re.search(r"/\d{7,}$", clean):
                    seen_urls.add(clean)
                    found += 1

            if found == 0:
                break
            page_num += 1

        for idx, ad_url in enumerate(sorted(seen_urls), start=1):
            if ad_url in existing_by_url and existing_by_url[ad_url].get("lockedByAdmin"):
                scraped_list.append(existing_by_url[ad_url])
                continue

            try:
                page.goto(ad_url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(1600)

                title = page.locator("h1").first.inner_text().strip()
                body_text = page.locator("body").inner_text()

                price_el = page.locator("[data-testid='price'], span:has-text('€')").first
                price = parse_price(price_el.inner_text() if price_el.count() else "")
                if price <= 100:
                    continue

                desc_el = page.locator("[data-testid='description'], div:has-text('Specifications:')").first
                desc = desc_el.inner_text().strip() if desc_el.count() else body_text

                imgs = page.locator("img[src*='donedeal.ie'], img[src*='dd-media']").all()
                photos = []
                for img in imgs:
                    src = img.get_attribute("src") or ""
                    if src and "logo" not in src.lower() and "avatar" not in src.lower():
                        hi_res = re.sub(r"_(small|medium|thumb)\.", "_large.", src)
                        if hi_res not in photos:
                            photos.append(hi_res)

                extras = re.findall(r"[●•\-]\s*([^\n\r●•]+)", desc)
                extras = [e.strip() for e in extras if 2 < len(e.strip()) < 45][:10]
                if not extras:
                    extras = ["Habitation Report", "CRIS Checked", "32-County Delivery"]

                prev = existing_by_url.get(ad_url, {})
                scraped_list.append({
                    "id": prev.get("id", int(time.time() * 1000) + idx),
                    "source": "donedeal",
                    "status": prev.get("status", "Available"),
                    "featured": prev.get("featured", False),
                    "make": detect_make(title),
                    "title": title,
                    "year": parse_year(f"{title} {desc}"),
                    "berth": parse_berth(f"{title} {desc}"),
                    "layout": parse_layout(f"{title} {desc}"),
                    "price": price,
                    "miro": parse_spec(r"MIRO[:\s]+([0-9]+\s*(?:kg)?)", desc),
                    "mtplm": parse_spec(r"MTPLM[:\s]+([0-9]+\s*(?:kg)?)", desc),
                    "length": parse_spec(r"Shipping Length[:\s]+([0-9.]+\s*m?)", desc),
                    "extras": extras,
                    "image": photos[0] if photos else "",
                    "gallery": photos[:10],
                    "donedealUrl": ad_url,
                })
                time.sleep(0.5)
            except Exception as e:
                print(f"[WARN] Failed {ad_url}: {e}")

        browser.close()

    combined = manual_items + scraped_list
    payload = {
        "updatedAt": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "count": len(combined),
        "caravans": combined,
    }
    STOCK_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"[DONE] Synced {len(combined)} total caravans.")


if __name__ == "__main__":
    scrape()
