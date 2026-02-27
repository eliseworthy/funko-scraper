#!/usr/bin/env python3
"""
Funko.com In-Stock Inventory Scraper (Playwright version)
Scrapes funko.com for in-stock items and outputs a CSV with:
- Item name
- Price
- Franchise
- Whether it's a Bitty Pop

Setup:
    pip3 install playwright
    python3 -m playwright install chromium

Usage:
    python3 funko_scraper.py
    python3 funko_scraper.py --output my_funko_inventory.csv --pages 100
    python3 funko_scraper.py --debug   (prints raw HTML of first tile to help diagnose issues)
"""

import csv
import re
import time
import argparse
from datetime import datetime
from typing import List, Dict

try:
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
except ImportError:
    print("Playwright is not installed. Please run:")
    print("  pip3 install playwright")
    print("  python3 -m playwright install chromium")
    exit(1)

SHOP_URL = "https://funko.com/all-funko-products/"
PAGE_SIZE = 24

# Maps substrings found in Funko image URLs to clean franchise names.
# The image filenames follow patterns like: "88816a_DC_Heroes_Superman..."
# Order matters — more specific entries should come first.
IMAGE_URL_FRANCHISE_MAP = [
    ("Star_Wars",       "Star Wars"),
    ("Mandalorian",     "The Mandalorian"),
    ("DC_Heroes",       "DC"),
    ("DC_Comics",       "DC"),
    ("Marvel",          "Marvel"),
    ("Spider-Man",      "Marvel"),
    ("Deadpool",        "Marvel"),
    ("Disney",          "Disney"),
    ("Pixar",           "Pixar"),
    ("Pokemon",         "Pokémon"),
    ("Naruto",          "Naruto"),
    ("Dragon_Ball",     "Dragon Ball"),
    ("Demon_Slayer",    "Demon Slayer"),
    ("One_Piece",       "One Piece"),
    ("Jujutsu",         "Jujutsu Kaisen"),
    ("My_Hero",         "My Hero Academia"),
    ("Avatar",          "Avatar: The Last Airbender"),
    ("Hello_Kitty",     "Hello Kitty"),
    ("Anime",           "Anime"),
    ("NBA",             "NBA"),
    ("NFL",             "NFL"),
    ("MLB",             "MLB"),
    ("WNBA",            "WNBA"),
    ("WWE",             "WWE"),
    ("MLS",             "MLS"),
    ("Five_Nights",     "Five Nights at Freddy's"),
    ("FNAF",            "Five Nights at Freddy's"),
    ("Harry_Potter",    "Harry Potter"),
    ("Lord_of_the_Rings","Lord of the Rings"),
    ("Stranger_Things", "Stranger Things"),
    ("Game_of_Thrones", "Game of Thrones"),
    ("Walking_Dead",    "The Walking Dead"),
    ("Retro_Toys",      "Retro Toys"),
    ("Care_Bears",      "Care Bears"),
    ("Video_Games",     "Video Games"),
]


def parse_franchise_from_image_url(url: str) -> str:
    """Extract franchise from Funko image URL by matching known substrings."""
    for key, franchise in IMAGE_URL_FRANCHISE_MAP:
        if key.lower() in url.lower():
            return franchise
    # Last resort: grab the segment after the SKU number in the filename
    # e.g. "88816a_DC_Heroes_Superman..." -> "DC Heroes"
    match = re.search(r'/\d+[a-z]?_([A-Za-z_]+?)_', url)
    if match:
        return match.group(1).replace("_", " ").title()
    return ""


def parse_franchise_from_name(name: str) -> str:
    """
    Fallback: parse franchise from product name.
    Funko names often follow: "Pop! Franchise: Character - Detail"
    e.g. "Pop! DC Heroes: Superman" -> "DC Heroes"
    """
    match = re.search(r':\s*([^-–\n]+?)(?:\s*[-–]|$)', name)
    if match:
        return match.group(1).strip()
    return ""


def scrape_funko(max_pages: int, delay: float = 2.0, debug: bool = False) -> List[Dict]:
    all_products = []
    seen_names = set()

    print(f"Starting Funko.com scrape (up to {'unlimited' if max_pages == 9999 else max_pages} pages)...")
    print("Opening browser...\n")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        )
        page = context.new_page()

        for page_num in range(1, max_pages + 1):
            start = (page_num - 1) * PAGE_SIZE
            url = f"{SHOP_URL}?start={start}&sz={PAGE_SIZE}"
            print(f"  Fetching page {page_num}...", end=" ", flush=True)

            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_selector(".product-tile, .product-grid, [class*='product']", timeout=15000)
                time.sleep(delay)
            except PlaywrightTimeoutError:
                print("Timed out waiting for products. Stopping.")
                break
            except Exception as e:
                print(f"Error: {e}. Stopping.")
                break

            if debug and page_num == 1:
                raw_html = page.evaluate("""() => {
                    const selectors = ['.product-tile', '.product-item', '[data-pid]', '.grid-tile'];
                    for (const sel of selectors) {
                        const el = document.querySelector(sel);
                        if (el) return el.outerHTML;
                    }
                    return document.body.innerHTML.substring(0, 3000);
                }""")
                print("\n\n========== DEBUG: First product tile HTML ==========")
                print(raw_html[:3000])
                print("====================================================\n")

            products_on_page = page.evaluate("""() => {
                const results = [];
                const selectors = [
                    '.product-tile', '.product-item',
                    '[class*="product-tile"]', '[data-pid]', '.grid-tile'
                ];
                let tiles = [];
                for (const sel of selectors) {
                    tiles = document.querySelectorAll(sel);
                    if (tiles.length > 0) break;
                }
                tiles.forEach(tile => {
                    // Name
                    let name = '';
                    const nameSelectors = [
                        '.pdp-link a', '.product-name', '.tile-body .pdp-link',
                        '[class*="product-name"]', '.product-tile__name',
                        'a[class*="name"]', 'h2', 'h3'
                    ];
                    for (const sel of nameSelectors) {
                        const el = tile.querySelector(sel);
                        if (el && el.innerText.trim()) { name = el.innerText.trim(); break; }
                    }

                    // Price
                    let price = '';
                    const priceSelectors = [
                        '.price .value', '.sales .value', '[class*="price"] .value',
                        '.price-section .price', '.product-tile__price',
                        '[class*="price"]', '.money'
                    ];
                    for (const sel of priceSelectors) {
                        const el = tile.querySelector(sel);
                        if (el && el.innerText.trim()) { price = el.innerText.trim(); break; }
                    }

                    // Image URL — used to extract franchise
                    let imageUrl = '';
                    const img = tile.querySelector('img.tile-main-image, img[data-src], img.tile-image');
                    if (img) {
                        imageUrl = img.getAttribute('data-src') || img.getAttribute('src') || '';
                    }

                    if (name) results.push({ name, price: price || 'N/A', imageUrl });
                });
                return results;
            }""")

            new_count = 0
            for p_data in products_on_page:
                name = p_data["name"]
                if not name or name in seen_names:
                    continue
                seen_names.add(name)

                # Try image URL first, fall back to parsing the name
                image_url = p_data.get("imageUrl", "")
                franchise = parse_franchise_from_image_url(image_url) if image_url else ""
                if not franchise:
                    franchise = parse_franchise_from_name(name)

                all_products.append({
                    "name": name,
                    "price": p_data["price"],
                    "franchise": franchise,
                    "is_bitty_pop": "Yes" if "bitty pop" in name.lower() else "No",
                })
                new_count += 1

            print(f"Found {new_count} new items (total: {len(all_products)})")

            if new_count == 0:
                print("  No new items. End of results.")
                break

        browser.close()

    return all_products


def write_csv(products: List[Dict], output_path: str):
    fieldnames = ["name", "price", "franchise", "is_bitty_pop"]
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(products)
    print(f"\nSaved {len(products)} items to: {output_path}")


def main():
    parser = argparse.ArgumentParser(description="Scrape Funko.com in-stock inventory to CSV.")
    parser.add_argument("--output", "-o",
        default=f"funko_inventory_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
        help="Output CSV filename")
    parser.add_argument("--pages", "-p", type=int, default=9999,
        help="Maximum number of pages to scrape (default: unlimited)")
    parser.add_argument("--delay", "-d", type=float, default=2.0,
        help="Seconds to wait for page to render (default: 2.0)")
    parser.add_argument("--debug", action="store_true",
        help="Print raw HTML of first product tile to diagnose scraping issues")
    args = parser.parse_args()

    products = scrape_funko(max_pages=args.pages, delay=args.delay, debug=args.debug)

    if not products:
        print("\nNo products were scraped.")
        print("Try running with --delay 4 to give pages more time to load.")
        return

    bitty_pops = [p for p in products if p["is_bitty_pop"] == "Yes"]
    print(f"\n--- Summary ---")
    print(f"Total items:  {len(products)}")
    print(f"Bitty Pops:   {len(bitty_pops)}")
    print(f"Other items:  {len(products) - len(bitty_pops)}")

    products = [p for p in products if p["franchise"] != "Five Nights at Freddy's"]

    write_csv(products, args.output)


if __name__ == "__main__":
    main()
