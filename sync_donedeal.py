import json
import os
import re
import time
from datetime import datetime, timezone
from playwright.sync_api import sync_playwright

DEALER_URL = "https://www.donedeal.ie/dealer/james-delaney-caravans-ltd"
STOCK_FILE = "stock.json"

KNOWN_MAKES = ["Swift", "Bailey", "Elddis", "Coachman", "Adria", "Compass", "Lunar", "Sprite", "Abbey", "Sterling", "Buccaneer"]


def load_existing_stock():
    if not os.path.exists(STOCK_FILE):
        return []
    try:
        with open(STOCK_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data.get("caravans", [])
    except Exception:
        return []


def detect_make(title: str) -> str:
    for make in KNOWN_MAKES:
        if re.search(rf"\b{re.escape(make)}\b", title, re.IGNORECASE):
            return make
    return "Swift"


def detect_year(title: str, text: str) -> int:
    match = re.search(r"\b(200[5-9]|201\d|202[0-6])\b", f"{title} {text}")
    return int(match.group(1)) if match else 2018


def detect_berth(title: str, text: str) -> int:
    match = re.search(r"\b([2-6])\s*berth\b", f"{title} {text}", re.IGNORECASE)
    return int(match.group(1)) if match else 4


def detect_layout(title: str, text: str) -> str:
    combined = f"{title} {text}".lower()
    if "island" in combined:
        return "Island Bed"
    if "bunk" in combined:
        return "Bunk Beds"
    if "end washroom" in combined or "end bathroom" in combined:
        return "End Bathroom"
    if "fixed bed" in combined:
        return "Fixed Bed"
    return "Island Bed"


def clean_price(raw: str) -> int:
    digits = re.sub(r"[^\d]", "", raw or "")
    return int(digits) if digits else 0


def extract_gallery_images(page) -> list[str]:
    """Collects all high-resolution DoneDeal gallery images for the open advert."""
    urls = page.evaluate("""() => {
        const found = new Set();
        // 1. Check all img tags and srcsets
        document.querySelectorAll('img').forEach(img => {
            const candidates = [img.currentSrc, img.src, img.getAttribute('data-src')];
            const srcset = img.getAttribute('srcset');
            if (srcset) {
                srcset.split(',').forEach(part => {
                    const u = part.trim().split(' ')[0];
                    if (u) candidates.push(u);
                });
            }
            candidates.forEach(u => {
                if (!u || !u.startsWith('http')) return;
                if (u.includes('donedeal') || u.includes('dd-cdn') || u.includes('cloudfront') || u.includes('s3')) {
                    if (!/avatar|logo|icon|badge|sprite|placeholder/i.test(u)) {
                        // Upgrade thumbnail sizes to full resolution if present
                        const hiRes = u.replace(/\/(thumb|small|medium|card)\//gi, '/large/')
                                       .replace(/(_thumb|_small|_medium)(\.[a-z]+)$/i, '$2');
                        found.add(hiRes);
                    }
                }
            });
        });

        // 2. Check embedded JSON / Next.js state for full photo arrays
        document.querySelectorAll('script').forEach(s => {
            const txt = s.textContent || '';
            const matches = txt.match(/https?:\\/\\/[^"'\\s<>]+\\.(?:jpg|jpeg|png|webp)(?:\\?[^"'\\s<>]*)?/gi);
            if (matches) {
                matches.forEach(m => {
                    if (!/avatar|logo|icon|badge|sprite|placeholder/i.test(m)) {
                        found.add(m);
                    }
                });
            }
        });
        return Array.from(found);
    }""")

    # Deduplicate while preserving order
    unique = []
    seen_base = set()
    for u in urls:
        base = u.split("?")[0]
        if base not in seen_base:
            seen_base.add(base)
            unique.append(u)
    return unique[:25]


def scrape_donedeal():
    existing = load_existing_stock()
    manual_items = [c for c in existing if c.get("source") == "manual"]
    locked_by_url = {c.get("donedealUrl"): c for c in existing if c.get("lockedByAdmin") and c.get("donedealUrl")}
    locked_by_id = {str(c.get("id")): c for c in existing if c.get("lockedByAdmin")}

    synced_items = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1366, "height": 900}
        )
        page = context.new_page()
        page.goto(DEALER_URL, wait_until="networkidle", timeout=60000)
        time.sleep(3)

        # Accept cookie banner if present
        for btn_text in ["Accept All", "Accept", "Agree"]:
            try:
                page.get_by_role("button", name=re.compile(btn_text, re.I)).first.click(timeout=2000)
                break
            except Exception:
                pass

        # Scroll down to load all dealer listings
        for _ in range(6):
            page.mouse.wheel(0, 1800)
            time.sleep(0.8)

        # Collect all advert links from dealer storefront
        ad_links = page.evaluate("""() => {
            const links = new Set();
            document.querySelectorAll('a[href]').forEach(a => {
                const href = a.href;
                if (/donedeal\\.ie\\/(caravans|campers|trailers|motors).*\\/\\d+/.test(href)) {
                    links.add(href.split('?')[0]);
                }
            });
            return Array.from(links);
        }""")

        print(f"Found {len(ad_links)} DoneDeal adverts.")

        for idx, ad_url in enumerate(ad_links):
            ad_id_match = re.search(r"/(\d+)$", ad_url)
            ad_id = int(ad_id_match.group(1)) if ad_id_match else (100000 + idx)

            # Respect admin-locked items if already saved
            if ad_url in locked_by_url:
                synced_items.append(locked_by_url[ad_url])
                continue
            if str(ad_id) in locked_by_id:
                synced_items.append(locked_by_id[str(ad_id)])
                continue

            try:
                detail_page = context.new_page()
                detail_page.goto(ad_url, wait_until="domcontentloaded", timeout=45000)
                time.sleep(2.2)

                # Click gallery / next photo button a few times to trigger lazy-loaded images
                try:
                    next_btn = detail_page.locator("button[aria-label*='Next'], button[class*='next']").first
                    for _ in range(6):
                        if next_btn.is_visible(timeout=500):
                            next_btn.click(timeout=500)
                            time.sleep(0.3)
                except Exception:
                    pass

                title = (detail_page.locator("h1").first.inner_text(timeout=3000) or "").strip()
                body_text = detail_page.locator("body").inner_text(timeout=3000) or ""

                # Extract price
                price_match = re.search(r"€\s*([\d,]+)", body_text)
                price = clean_price(price_match.group(1)) if price_match else 0

                # Extract description block
                desc = ""
                for sel in ["[data-testid='description']", "[class*='Description']", "section p"]:
                    try:
                        txt = detail_page.locator(sel).first.inner_text(timeout=1000).strip()
                        if len(txt) > 30:
                            desc = txt
                            break
                    except Exception:
                        pass

                images = extract_gallery_images(detail_page)
                cover_image = images[0] if images else ""

                # Extract weights / length if mentioned in description
                miro_m = re.search(r"miro[:\s]*(\d{3,4}\s*kg)", body_text, re.I)
                mtplm_m = re.search(r"mtplm[:\s]*(\d{3,4}\s*kg)", body_text, re.I)
                len_m = re.search(r"(\d\.\d{1,2}\s*m)\b", body_text, re.I)

                item = {
                    "id": ad_id,
                    "source": "donedeal",
                    "donedealUrl": ad_url,
                    "status": "Available",
                    "make": detect_make(title),
                    "title": title or f"Touring Caravan #{ad_id}",
                    "year": detect_year(title, desc),
                    "berth": detect_berth(title, desc),
                    "layout": detect_layout(title, desc),
                    "price": price,
                    "miro": miro_m.group(1) if miro_m else "On Request",
                    "mtplm": mtplm_m.group(1) if mtplm_m else "On Request",
                    "length": len_m.group(1) if len_m else "On Request",
                    "description": desc,
                    "extras": ["Habitation Report", "CRIS Checked", "32-County Delivery"],
                    "image": cover_image,
                    "images": images
                }
                synced_items.append(item)
                print(f"[{idx + 1}/{len(ad_links)}] Synced '{item['title']}' ({len(images)} photos)")
                detail_page.close()
            except Exception as err:
                print(f"Skipping {ad_url}: {err}")

        browser.close()

    # Keep existing fallback/synced stock if DoneDeal blocked headless request
    if not synced_items and existing:
        print("No new DoneDeal ads fetched; retaining existing stock.json.")
        return

    combined = manual_items + synced_items
    payload = {
        "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "count": len(combined),
        "caravans": combined
    }

    with open(STOCK_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    print(f"Saved {len(combined)} caravans to {STOCK_FILE}.")


if __name__ == "__main__":
    scrape_donedeal()
