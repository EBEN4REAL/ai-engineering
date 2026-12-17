
from src.visual_quality import VisualQualityEvaluator

import hashlib
import html
import re
import time

from pathlib import Path
from io import BytesIO

import requests
from PIL import Image, ImageOps
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


class HistoricalImageRetriever:

    API_URL = (
        "https://commons.wikimedia.org/w/api.php"
    )

    def __init__(
        self,
        cache_dir: Path,
        contact: str,
    ):
        from compliance.registry import check_retrieval
        check_retrieval('Wikimedia')

        self.cache_dir = cache_dir.resolve()
        self.cache_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.session = requests.Session()

        self.session.headers.update({
            "User-Agent": (
                f"GildedEchoStudio/1.0 ({contact})"
            )
        })

        retry = Retry(
            total=4,
            backoff_factor=2,
            status_forcelist=[
                429, 500, 502, 503, 504
            ],
            allowed_methods=["GET"],
            respect_retry_after_header=True,
        )

        self.session.mount(
            "https://",
            HTTPAdapter(max_retries=retry),
        )

        from costs.runtime import metered_session
        self.session = metered_session(self.session)

        self.used_images = set()

        self.evaluator = VisualQualityEvaluator()

    @staticmethod
    def clean_text(value: str) -> str:

        value = re.sub(
            r"<[^>]+>",
            "",
            value,
        )

        return html.unescape(value).strip()

    @staticmethod
    def get_metadata(
        metadata: dict,
        key: str,
    ) -> str:

        return str(
            metadata.get(key, {}).get(
                "value", ""
            )
        )

    @staticmethod
    def allowed_license(license_name: str) -> bool:

        license_name = license_name.strip().lower()

        if license_name in {
            "public domain",
            "cc0",
            "cc0 1.0",
        }:
            return True

        # Restrict to standard CC BY licenses, including national ports such
        # as "CC BY 2.5 dk" (still attribution-only).
        # Exclude NC, ND and BY-SA for this pipeline.
        return bool(
            re.fullmatch(
                r"cc by (1\.0|2\.0|2\.5|3\.0|4\.0)( [a-z]{2}(-[a-z]{2})?)?",
                license_name,
            )
        )

    
    @staticmethod
    def normalize_query(query: str) -> str:
        corrections = {"ruinss": "ruins", "mapss": "maps", "portraitss": "portraits", "paintingg": "painting", "soldierss": "soldiers"}
        return " ".join(corrections.get(word.casefold(), word) for word in query.split())

    @staticmethod
    def alternative_queries(query: str) -> list[str]:
        alternatives = [query]
        # These alternatives are specific to the current Rome documentary.
        mappings = {
            "military camp": ["Roman fort ruins", "Gerulata Roman fort", "Vindolanda Roman fort"],
            "map": ["Western Roman Empire map", "Roman Empire historical map"],
            "senate": ["Roman Senate painting", "Roman senators illustration"],
            "coin": ["Ancient Roman coins", "Roman imperial coinage"],
            "soldier": ["Roman legionary illustration", "Roman military relief"],
            "battle": ["Roman battle painting", "Roman army historical artwork"],
            "portrait": ["Roman emperor marble bust", "Ancient Roman portrait sculpture"],
            "ruins": ["Roman archaeological ruins", "Roman architecture ruins"],
            "citizen": ["Ancient Roman daily life painting"],
            "econom": ["Ancient Roman marketplace painting", "Roman trade historical illustration"],
        }
        if "roman" in query.casefold() or "rome" in query.casefold():
            for keyword, values in mappings.items():
                if keyword in query.casefold():
                    alternatives.extend(values)
        return list(dict.fromkeys(alternatives))

    def search(self, query: str) -> list[dict]:

        query = self.normalize_query(query)

        allowed_extensions = (
            ".jpg",
            ".jpeg",
            ".png",
            ".webp",
            ".svg",
            ".tiff",
            ".tif",
        )

        allowed_mime_types = {
            "image/jpeg",
            "image/png",
            "image/webp",
            "image/tiff",
            "image/svg+xml",
        }

        blocked_keywords = (
            "book cover",
            "front cover",
            "back cover",
            "book spine",
            "dust jacket",
            "endpaper",
            "blank page",
            "fabric texture",
            "book binding",
            "paper texture",
            "decorative pattern",
            "title page",
            "frontispiece",
        )

        params = {
            "maxlag": 5,
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "generator": "search",
            "gsrsearch": query,
            "gsrnamespace": 6,
            "gsrlimit": 50,
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": 1920,
        }

        response = self.session.get(
            self.API_URL,
            params=params,
            timeout=60,
        )

        response.raise_for_status()

        data = response.json()

        if "error" in data:
            raise RuntimeError(data["error"])

        pages = data.get(
            "query", {}
        ).get("pages", [])

        # Preserve Wikimedia's search relevance ranking.
        pages.sort(
            key=lambda page: page.get("index", 9999)
        )

        results = []

        rejected_format = 0
        rejected_keywords = 0
        rejected_license = 0
        rejected_resolution = 0

        for page in pages:

            title = page.get("title", "")

            normalized_title = title.casefold()

            # Reject scanned books, PDFs and documents.
            if not normalized_title.endswith(
                allowed_extensions
            ):

                rejected_format += 1
                continue

            # Reject known undesirable visual subjects.
            if any(
                keyword in normalized_title
                for keyword in blocked_keywords
            ):

                rejected_keywords += 1
                continue

            image_info = page.get(
                "imageinfo", []
            )

            if not image_info:
                continue

            info = image_info[0]

            mime_type = info.get(
                "mime", ""
            ).lower()

            if mime_type not in allowed_mime_types:

                rejected_format += 1
                continue

            metadata = info.get(
                "extmetadata", {}
            )

            license_name = self.get_metadata(
                metadata,
                "LicenseShortName",
            )

            if not self.allowed_license(
                license_name
            ):

                rejected_license += 1
                continue

            width = info.get("width", 0)
            height = info.get("height", 0)

            if width < 800 or height < 500:

                rejected_resolution += 1
                continue

            # SVG files require a rasterized thumbnail
            # because Pillow cannot directly decode SVG.
            if mime_type == "image/svg+xml":

                url = info.get("thumburl")

            else:

                url = (
                    info.get("thumburl")
                    or info.get("url")
                )

            original_url = info.get("url")

            if not url or not original_url:
                continue

            artist = self.clean_text(
                self.get_metadata(
                    metadata,
                    "Artist",
                )
            )

            credit = self.clean_text(
                self.get_metadata(
                    metadata,
                    "Credit",
                )
            )

            description = self.clean_text(
                self.get_metadata(
                    metadata,
                    "ImageDescription",
                )
            )

            asset = {
                "title": title,
                "url": url,
                "original_url": original_url,
                "source": info.get("descriptionurl"),
                "license": license_name,
                "license_url": self.get_metadata(
                    metadata,
                    "LicenseUrl",
                ),
                "artist": artist,
                "credit": credit,
                "provider": "Wikimedia",
                "rights_metadata": {k:metadata[k].get('value') for k in ('Artist','Credit','Copyrighted','Restrictions','UsageTerms','LicenseShortName','LicenseUrl','AttributionRequired') if isinstance(metadata.get(k),dict)},
                "description": description,
                "modifications": (
                    "Resized, composed and animated"
                ),
                "width": width,
                "height": height,
                "mime_type": mime_type,
                "search_query": query,
                "search_rank": page.get(
                    "index", 9999
                ),
            }

            results.append(asset)

        print(
            f"\nWikimedia search summary: {query}",
            flush=True,
        )

        print(f"Total results: {len(pages)}")

        print(
            f"Rejected file formats: "
            f"{rejected_format}"
        )

        print(
            f"Rejected undesirable subjects: "
            f"{rejected_keywords}"
        )

        print(
            f"Rejected licenses: "
            f"{rejected_license}"
        )

        print(
            f"Rejected low resolution: "
            f"{rejected_resolution}"
        )

        print(
            f"Eligible image candidates: "
            f"{len(results)}",
            flush=True,
        )

        return results

    def download(self, asset: dict) -> Path:

        filename = hashlib.sha256(
            asset["url"].encode()
        ).hexdigest()[:20]

        output = (
            self.cache_dir / f"{filename}.jpg"
        )

        if output.exists():

            with Image.open(output) as image:
                image.verify()

            from compliance.provenance import attach
            attach(asset,output)
            return output

        response = self.session.get(
            asset["url"],
            timeout=90,
            stream=True,
        )

        response.raise_for_status()

        max_bytes = 30 * 1024 * 1024

        with response:

            content = bytearray()

            for chunk in response.iter_content(
                chunk_size=65536
            ):

                content.extend(chunk)

                if len(content) > max_bytes:
                    raise ValueError(
                        "Image exceeds download limit"
                    )

        with Image.open(
            BytesIO(content)
        ) as source:

            image = ImageOps.exif_transpose(
                source
            ).convert("RGB")

            image.thumbnail((2560, 2560))

            image.save(
                output,
                format="JPEG",
                quality=95,
            )
        from compliance.provenance import retrieved,attach
        retrieved(output,asset['url'],source_sha256=hashlib.sha256(content).hexdigest())
        attach(asset,output,changes=['EXIF orientation applied','converted/scaled to RGB JPEG'])
        return output

    def retrieve(self, query: str, fallback_query: str | None = None,
                 narration: str = "") -> dict:
        query = self.normalize_query(query)
        if not query:
            raise ValueError("Search query cannot be empty")
        queries = self.alternative_queries(query)
        if fallback_query:
            queries.append(self.normalize_query(fallback_query))
        attempted_urls = set()
        best = None
        best_score = -1.0
        evaluated = 0
        max_evaluations = 24
        for search_query in dict.fromkeys(queries):
            if evaluated >= max_evaluations:
                break
            print(f"Searching: {search_query}", flush=True)
            try:
                candidates = self.search(search_query)
            except (requests.RequestException, RuntimeError) as error:
                from costs.ledger import FinancialStop
                if isinstance(error, FinancialStop):
                    raise
                print(f"Search failed: {error}", flush=True)
                continue
            candidates.sort(key=lambda item: (item["original_url"] in self.used_images, item.get("search_rank", 9999)))
            for candidate in candidates[:10]:
                if evaluated >= max_evaluations:
                    break
                url = candidate["original_url"]
                if url in attempted_urls:
                    continue
                attempted_urls.add(url)
                try:
                    path = self.download(candidate)
                except (requests.RequestException, OSError, ValueError) as error:
                    print(f"Download failed: {error}", flush=True)
                    continue
                evaluated += 1
                # Fail visibly on a vision-runtime error; never accept an unreviewed asset.
                assessment = self.evaluator.evaluate(image_path=path, narration=narration, search_query=query)
                print(f"{candidate['title']}: relevance={assessment.relevance_score}, quality={assessment.quality_score}, historical={assessment.is_historically_appropriate}, texture={assessment.is_texture_or_background}, cover={assessment.is_book_cover}", flush=True)
                print(f"Reason: {assessment.reason}", flush=True)
                if (assessment.is_texture_or_background or assessment.is_book_cover
                        or not assessment.is_historically_appropriate):
                    continue
                asset = {**candidate, "local_path": str(path), "search_query": search_query,
                         "visual_assessment": assessment.model_dump()}
                score = 0.7 * assessment.relevance_score + 0.3 * assessment.quality_score
                if assessment.relevance_score >= 70 and assessment.quality_score >= 45:
                    asset["selection_type"] = "accepted"
                    self.used_images.add(url)
                    print(f"ACCEPTED: {asset['title']}", flush=True)
                    time.sleep(1)
                    return asset
                if assessment.relevance_score >= 55 and assessment.quality_score >= 40 and score > best_score:
                    best, best_score = asset, score
        if best is not None:
            best["selection_type"] = "fallback_requires_review"
            self.used_images.add(best["original_url"])
            print(f"REVIEW REQUIRED: {best['title']}", flush=True)
            return best
        raise RuntimeError(f"No suitable historical image found for: {query}. Manual replacement required.")
