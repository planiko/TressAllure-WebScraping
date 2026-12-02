import csv
import os
import re
import time
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup


INPUT_FILE = "input.csv"
OUTPUT_FILE = "output.csv"

LINK_COLUMN = "Link"

REQUEST_TIMEOUT = 30
DELAY_BETWEEN_REQUESTS = 1  # seconds; adjust if needed


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"
    )
}


OUTPUT_COLUMNS = [
    "opened_url",
    "product_title",
    "short_description_html",
    "specs_table_html",
    "description_html",
    "product_images",
    "status",
]


def inner_html(element):
    """
    Return the inner HTML of a BeautifulSoup element.
    If the element is missing, return 'not found'.
    """
    if not element:
        return "not found"

    return element.decode_contents().strip() or "not found"


def outer_html(element):
    """
    Return the full HTML of a BeautifulSoup element.
    If the element is missing, return 'not found'.
    """
    if not element:
        return "not found"

    return str(element).strip() or "not found"


def clean_image_url(raw_url, page_url):
    """
    Convert image URLs like:
    //tressallure.com/cdn/shop/files/air-front.png?v=1770137574&amp;width=128

    Into:
    https://tressallure.com/cdn/shop/files/air-front.png?v=1770137574
    """
    if not raw_url:
        return None

    # BeautifulSoup usually decodes &amp; into &, but this also handles raw strings.
    url = raw_url.replace("&amp;", "&").strip()

    # Convert protocol-relative URLs to https.
    if url.startswith("//"):
        url = "https:" + url
    else:
        url = urljoin(page_url, url)

    # Remove width parameter, whether it is the first or later query parameter.
    url = re.sub(r"([?&])width=\d+(&)?", r"\1", url)

    # Clean leftover query separators.
    url = url.replace("?&", "?").replace("&&", "&")
    url = re.sub(r"[?&]$", "", url)

    return url


def extract_product_images(soup, page_url):
    """
    Find all product images inside:
    <div class="swiper swiper--product-gallery">

    Return comma-separated cleaned image URLs, or 'not found'.
    """
    gallery = soup.find("div", class_="swiper swiper--product-gallery")

    # More robust fallback because class matching can be sensitive with multiple classes.
    if not gallery:
        gallery = soup.select_one("div.swiper.swiper--product-gallery")

    if not gallery:
        return "not found"

    image_urls = []

    for img in gallery.find_all("img"):
        src = img.get("src")
        cleaned = clean_image_url(src, page_url)

        if cleaned and cleaned not in image_urls:
            image_urls.append(cleaned)

    return ", ".join(image_urls) if image_urls else "not found"


def scrape_product(url):
    """
    Scrape one product URL and return a dictionary matching OUTPUT_COLUMNS.
    Missing elements are returned as 'not found'.
    """
    result = {
        "opened_url": url,
        "product_title": "not found",
        "short_description_html": "not found",
        "specs_table_html": "not found",
        "description_html": "not found",
        "product_images": "not found",
        "status": "success",
    }

    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT,
            allow_redirects=True,
        )

        # Save the final opened URL after redirects.
        result["opened_url"] = response.url

        response.raise_for_status()

    except requests.RequestException as error:
        result["status"] = f"request error: {error}"
        return result

    soup = BeautifulSoup(response.text, "html.parser")

    # Product title from <h1>
    h1 = soup.find("h1")
    if h1:
        result["product_title"] = h1.get_text(strip=True) or "not found"

    # Short description:
    # Find parent div with the requested classes, then inner div.product__text--content.
    short_description_block = soup.find(
        "div",
        class_="product__text product__block product__block--gap-3  product__text--none product__text--body caption caption--small",
    )

    # Robust fallback for multi-class matching.
    if not short_description_block:
        short_description_block = soup.select_one(
            "div.product__text.product__block.product__block--gap-3."
            "product__text--none.product__text--body.caption.caption--small"
        )

    if short_description_block:
        short_content = short_description_block.select_one("div.product__text--content")
        result["short_description_html"] = inner_html(short_content)

    # Specs table HTML from <table class="spec-table">
    spec_table = soup.find("table", class_="spec-table")
    if not spec_table:
        spec_table = soup.select_one("table.spec-table")

    if spec_table:
        result["specs_table_html"] = "<h2>Specifications</h2>" + outer_html(spec_table)

    # Description inner HTML from:
    # <div class="section-page-banner__text page-banner__entry rte ">
    description_div = soup.find(
        "div",
        class_="section-page-banner__text page-banner__entry rte ",
    )

    # Robust fallback for multi-class matching.
    if not description_div:
        description_div = soup.select_one(
            "div.section-page-banner__text.page-banner__entry.rte"
        )

    result["description_html"] = inner_html(description_div)

    # Product images
    result["product_images"] = extract_product_images(soup, result["opened_url"])

    return result


def output_file_needs_header(path):
    """
    Return True if output file does not exist or is empty.
    """
    return not os.path.exists(path) or os.path.getsize(path) == 0


def main():
    print(f"Reading URLs from {INPUT_FILE}...")

    with open(INPUT_FILE, "r", encoding="utf-8-sig", newline="") as infile:
        reader = csv.DictReader(infile)

        if LINK_COLUMN not in reader.fieldnames:
            raise ValueError(
                f'Column "{LINK_COLUMN}" was not found in {INPUT_FILE}. '
                f"Available columns: {reader.fieldnames}"
            )

        rows = list(reader)

    total_rows = len(rows)
    print(f"Found {total_rows} rows.")

    write_header = output_file_needs_header(OUTPUT_FILE)

    with open(OUTPUT_FILE, "a", encoding="utf-8", newline="") as outfile:
        writer = csv.DictWriter(outfile, fieldnames=OUTPUT_COLUMNS)

        if write_header:
            writer.writeheader()
            outfile.flush()

        for index, row in enumerate(rows, start=1):
            url = (row.get(LINK_COLUMN) or "").strip()

            if not url:
                result = {
                    "opened_url": "not found",
                    "product_title": "not found",
                    "short_description_html": "not found",
                    "specs_table_html": "not found",
                    "description_html": "not found",
                    "product_images": "not found",
                    "status": "missing URL",
                }
            else:
                print(f"Row {index}/{total_rows}: scraping {url}")
                result = scrape_product(url)

            writer.writerow(result)

            # Important: save after every link.
            outfile.flush()

            print(
                f"Finished row {index}/{total_rows} - "
                f"status: {result['status']}"
            )

            if index < total_rows:
                time.sleep(DELAY_BETWEEN_REQUESTS)

    print(f"Finished scraping all {total_rows} rows.")
    print(f"Output saved to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()