import csv
import json
import os
import re
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup


INPUT_FILE = "input.csv"
OUTPUT_FILE = "output-variants.csv"

LINK_COLUMN = "Link"

REQUEST_TIMEOUT = 30
DELAY_BETWEEN_REQUESTS = 1

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"
    )
}

OUTPUT_COLUMNS = [
    "opened_url",
    "product_variant_name",
    "sku",
    "quantity",
    "variant_image",
    "variant_swatch",
    "status",
]


def not_found(value):
    """
    Return 'not found' for empty / missing values.
    """
    if value is None:
        return "not found"

    value = str(value).strip()

    return value if value else "not found"


def clean_image_url(raw_url, page_url):
    """
    Convert image URLs like:

    //tressallure.com/cdn/shop/files/image.jpg?v=123&width=1200

    Into:

    https://tressallure.com/cdn/shop/files/image.jpg?v=123

    Also removes &amp;width=, ?width=, or &width=.
    """
    if not raw_url:
        return "not found"

    url = str(raw_url).replace("&amp;", "&").strip()

    if not url:
        return "not found"

    if url.startswith("//"):
        url = "https:" + url
    else:
        url = urljoin(page_url, url)

    # Remove width query parameter wherever it appears.
    url = re.sub(r"([?&])width=[^&]*(&)?", r"\1", url)

    # Clean leftover query separators.
    url = url.replace("?&", "?").replace("&&", "&")
    url = re.sub(r"[?&]$", "", url)

    return url or "not found"


def extract_url_from_style(style_value):
    """
    Extract URL from CSS like:

    --swatch--background: url(//example.com/image.jpg?v=123&width=50);
    """
    if not style_value:
        return None

    match = re.search(r"url\((.*?)\)", style_value)

    if not match:
        return None

    return match.group(1).strip().strip("'").strip('"')


def read_variants_json(soup):
    """
    Read variants from:

    <script type="application/json" data-all-variants>
      [...]
    </script>
    """
    script = soup.select_one("script[type='application/json'][data-all-variants]")

    if not script:
        return []

    raw_json = script.string or script.get_text(strip=True)

    if not raw_json:
        return []

    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError:
        return []

    if isinstance(data, list):
        return data

    return []


def build_option_lookup(soup, page_url):
    """
    Build lookup for option values.

    In your sample, Color inputs have:
    - value="Sandy Dune - SSB12/22/R10"
    - data-variant-quantity="19"
    - data-gallery-img="//...&width=1200"

    Their matching label contains:
    - <span class="swatch" style="--swatch--background: url(...&width=50);">

    This function maps each option value to:
    - quantity
    - variant image
    - variant swatch image
    """
    lookup = {}

    inputs = soup.select("input.variant-option-radio-input")

    for input_tag in inputs:
        option_value = input_tag.get("value") or input_tag.get("aria-label")

        if not option_value:
            continue

        option_value = option_value.strip()

        quantity = input_tag.get("data-variant-quantity")
        gallery_img = input_tag.get("data-gallery-img")

        variant_image = clean_image_url(gallery_img, page_url)

        swatch_url = None

        input_id = input_tag.get("id")
        if input_id:
            label = soup.find("label", attrs={"for": input_id})
            if label:
                swatch = label.select_one("span.swatch")
                if swatch:
                    swatch_url = extract_url_from_style(swatch.get("style"))

        variant_swatch = clean_image_url(swatch_url, page_url)

        lookup[option_value] = {
            "quantity": not_found(quantity),
            "variant_image": variant_image,
            "variant_swatch": variant_swatch,
        }

    return lookup


def find_variant_media(variant, option_lookup):
    """
    For each full Shopify variant, match its option values against the option lookup.

    Usually option1 is Color, which has image/swatch/quantity.
    If option1 has no image, try all options until one matches.
    """
    option_values = []

    for key in ["option1", "option2", "option3"]:
        if variant.get(key):
            option_values.append(str(variant.get(key)).strip())

    for option_value in option_values:
        if option_value in option_lookup:
            return option_lookup[option_value]

    return {
        "quantity": "not found",
        "variant_image": "not found",
        "variant_swatch": "not found",
    }


def scrape_variants(url):
    """
    Scrape one product URL and return a list of output rows.

    Each variant gets a new row.
    The opened URL is written only on the first variant row for that product.
    """
    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT,
            allow_redirects=True,
        )

        opened_url = response.url
        response.raise_for_status()

    except requests.RequestException as error:
        return [
            {
                "opened_url": url,
                "product_variant_name": "not found",
                "sku": "not found",
                "quantity": "not found",
                "variant_image": "not found",
                "variant_swatch": "not found",
                "status": f"request error: {error}",
            }
        ]

    soup = BeautifulSoup(response.text, "html.parser")

    variants = read_variants_json(soup)
    option_lookup = build_option_lookup(soup, opened_url)

    output_rows = []

    if variants:
        for index, variant in enumerate(variants):
            media = find_variant_media(variant, option_lookup)

            variant_name = (
                variant.get("name")
                or variant.get("public_title")
                or variant.get("title")
                or "not found"
            )

            output_rows.append(
                {
                    "opened_url": opened_url if index == 0 else "",
                    "product_variant_name": not_found(variant_name),
                    "sku": not_found(variant.get("sku")),
                    "quantity": media["quantity"],
                    "variant_image": media["variant_image"],
                    "variant_swatch": media["variant_swatch"],
                    "status": "success",
                }
            )

        return output_rows

    # Fallback: if data-all-variants JSON does not exist,
    # write one row per option input found.
    if option_lookup:
        for index, option_value in enumerate(option_lookup.keys()):
            media = option_lookup[option_value]

            output_rows.append(
                {
                    "opened_url": opened_url if index == 0 else "",
                    "product_variant_name": not_found(option_value),
                    "sku": "not found",
                    "quantity": media["quantity"],
                    "variant_image": media["variant_image"],
                    "variant_swatch": media["variant_swatch"],
                    "status": "success - fallback option input",
                }
            )

        return output_rows

    return [
        {
            "opened_url": opened_url,
            "product_variant_name": "not found",
            "sku": "not found",
            "quantity": "not found",
            "variant_image": "not found",
            "variant_swatch": "not found",
            "status": "no variants found",
        }
    ]


def output_file_needs_header(path):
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

        input_rows = list(reader)

    total_rows = len(input_rows)
    print(f"Found {total_rows} rows.")

    write_header = output_file_needs_header(OUTPUT_FILE)

    with open(OUTPUT_FILE, "a", encoding="utf-8", newline="") as outfile:
        writer = csv.DictWriter(outfile, fieldnames=OUTPUT_COLUMNS)

        if write_header:
            writer.writeheader()
            outfile.flush()

        for row_number, input_row in enumerate(input_rows, start=1):
            url = (input_row.get(LINK_COLUMN) or "").strip()

            if not url:
                output_rows = [
                    {
                        "opened_url": "not found",
                        "product_variant_name": "not found",
                        "sku": "not found",
                        "quantity": "not found",
                        "variant_image": "not found",
                        "variant_swatch": "not found",
                        "status": "missing URL",
                    }
                ]
            else:
                print(f"Row {row_number}/{total_rows}: scraping {url}")
                output_rows = scrape_variants(url)

            for output_row in output_rows:
                writer.writerow(output_row)

            # Save after each input link.
            outfile.flush()

            print(
                f"Finished row {row_number}/{total_rows} - "
                f"wrote {len(output_rows)} variant row(s)"
            )

            if row_number < total_rows:
                time.sleep(DELAY_BETWEEN_REQUESTS)

    print("Finished scraping all product variant URLs.")
    print(f"Output saved to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()