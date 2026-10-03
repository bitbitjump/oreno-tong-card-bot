from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


BASE_URL = "https://godfield.net"
LANGUAGES = ("zh-hant", "ja")
USER_AGENT = "Oreno-Tong-card-asset-sync/1.0"


def fetch(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=30) as response:
        if response.status != 200:
            raise RuntimeError(f"HTTP {response.status}: {url}")
        return response.read()


def load_language(language: str) -> dict:
    payload = fetch(f"{BASE_URL}/i18n/{language}.json")
    return json.loads(payload.decode("utf-8"))


def build_manifest(output_root: Path, *, refresh: bool) -> dict:
    translations = {language: load_language(language) for language in LANGUAGES}
    zh_items = translations["zh-hant"]["items"]
    ja_items = translations["ja"]["items"]
    if len(zh_items) != len(ja_items):
        raise RuntimeError("繁中與日文牌庫長度不同，拒絕用索引錯誤配對。")

    items: list[dict] = []
    failures: list[str] = []
    for index, (zh_item, ja_item) in enumerate(zip(zh_items, ja_items, strict=True)):
        identity = (zh_item["category"], zh_item["imageName"])
        if identity != (ja_item["category"], ja_item["imageName"]):
            raise RuntimeError(f"第 {index} 張牌的翻譯識別不一致：{identity}")

        category, image_name = identity
        relative_image = Path("images") / category / f"{image_name}.webp"
        destination = output_root / relative_image
        source_url = f"{BASE_URL}/images/items/{category}/{image_name}.webp"
        try:
            if refresh or not destination.exists():
                payload = fetch(source_url)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(payload)
            else:
                payload = destination.read_bytes()
        except (HTTPError, URLError, OSError, RuntimeError) as error:
            failures.append(f"{category}/{image_name}: {error}")
            continue

        item = dict(zh_item)
        item.update(
            {
                "id": f"{category}/{image_name}",
                "name_zh_hant": zh_item["name"],
                "name_ja": ja_item["name"],
                "image_path": relative_image.as_posix(),
                "image_source_url": source_url,
                "image_sha256": hashlib.sha256(payload).hexdigest(),
                "source_index": index,
            }
        )
        item.pop("name", None)
        items.append(item)

    if failures:
        raise RuntimeError("牌圖下載不完整：\n" + "\n".join(failures))

    return {
        "schema_version": 1,
        "source": BASE_URL,
        "source_languages": list(LANGUAGES),
        "synced_at": datetime.now(UTC).isoformat(),
        "item_count": len(items),
        "texts_zh_hant": translations["zh-hant"].get("texts", {}),
        "texts_ja": translations["ja"].get("texts", {}),
        "items": items,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="同步 God Field 牌表與已授權牌圖")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("src/card_party_bot/assets/godfield"),
        help="輸出資料夾",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="即使本機已有圖片也重新下載",
    )
    args = parser.parse_args()

    output_root = args.output.resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    manifest = build_manifest(output_root, refresh=args.refresh)
    manifest_path = output_root / "cards.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Synced {manifest['item_count']} cards to {output_root}")


if __name__ == "__main__":
    main()
