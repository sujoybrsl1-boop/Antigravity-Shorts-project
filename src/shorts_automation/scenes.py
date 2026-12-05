"""6-scene vertical 9:16 (1080x1920) cinematic visual generator with AI + archival + procedural fallbacks."""

from __future__ import annotations

import base64
import logging
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

from config.settings import Settings

logger = logging.getLogger("shorts_automation.scenes")

USER_AGENT = "USHistoryShortsBot/1.0 (https://github.com/sujoybrsl1-boop/Antigravity-Shorts-project)"


class SceneGenerator:
    """Produces 6 vertical 1080x1920 cinematic scenes via OpenAI, Gemini Imagen, Wikimedia/LOC, or FFmpeg."""

    def __init__(self, settings: Settings, timeout: float = 45.0) -> None:
        self.settings = settings
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    def generate_all(
        self,
        scenes: list[dict[str, Any]],
        dossier: dict[str, Any],
        images_dir: Path,
    ) -> list[dict[str, Any]]:
        images_dir.mkdir(parents=True, exist_ok=True)
        provider_pref = self.settings.scene_provider
        archival_pool = self._collect_archival_pool(dossier, images_dir / "_archival_raw")

        generated: list[dict[str, Any]] = []
        for idx, scene in enumerate(scenes, start=1):
            out_img = images_dir / f"scene_{idx:02d}.jpg"
            prompt = scene["image_prompt"]
            used_source = "procedural"

            if provider_pref in {"auto", "openai"} and self.settings.openai_api_key:
                if self._generate_openai_image(prompt, out_img):
                    used_source = f"openai:{self.settings.openai_image_model}"

            if used_source == "procedural" and provider_pref in {"auto", "gemini"} and self.settings.gemini_api_key:
                if self._generate_gemini_image(prompt, out_img):
                    used_source = f"gemini:{self.settings.gemini_imagen_model}"

            if used_source == "procedural" and provider_pref in {"auto", "wikimedia", "openai", "gemini"} and archival_pool:
                raw_plate = archival_pool[(idx - 1) % len(archival_pool)]
                variant_mode = (idx - 1) % 6
                if self._compose_archival_9x16(raw_plate, out_img, variant_mode):
                    used_source = f"archival_composited:{raw_plate.name}"

            if used_source == "procedural":
                self._render_procedural_9x16(out_img, idx, dossier)

            generated.append(
                {
                    "scene": idx,
                    "path": str(out_img),
                    "source": used_source,
                    "width": self.settings.video_width,
                    "height": self.settings.video_height,
                }
            )
            logger.info("Scene %d/6 ready (%s) -> %s", idx, used_source, out_img.name)

        return generated

    def _generate_openai_image(self, prompt: str, out_img: Path) -> bool:
        try:
            resp = requests.post(
                "https://api.openai.com/v1/images/generations",
                headers={
                    "Authorization": f"Bearer {self.settings.openai_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.settings.openai_image_model,
                    "prompt": prompt,
                    "size": "1024x1536",
                    "n": 1,
                },
                timeout=self.timeout,
            )
            resp.raise_for_status()
            item = resp.json()["data"][0]
            raw_path = out_img.with_suffix(".raw.png")
            if item.get("b64_json"):
                raw_path.write_bytes(base64.b64decode(item["b64_json"]))
            elif item.get("url"):
                img_resp = self.session.get(item["url"], timeout=self.timeout)
                img_resp.raise_for_status()
                raw_path.write_bytes(img_resp.content)
            else:
                return False

            self._normalize_image_9x16(raw_path, out_img)
            raw_path.unlink(missing_ok=True)
            return True
        except Exception as exc:
            logger.warning("OpenAI image generation failed, falling back: %s", exc)
            return False

    def _generate_gemini_image(self, prompt: str, out_img: Path) -> bool:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_imagen_model}:predict?key={self.settings.gemini_api_key}"
        )
        try:
            resp = requests.post(
                url,
                json={
                    "instances": [{"prompt": prompt}],
                    "parameters": {"sampleCount": 1, "aspectRatio": "9:16"},
                },
                timeout=self.timeout,
            )
            resp.raise_for_status()
            preds = resp.json().get("predictions") or []
            if not preds or not preds[0].get("bytesBase64Encoded"):
                return False
            raw_path = out_img.with_suffix(".raw.png")
            raw_path.write_bytes(base64.b64decode(preds[0]["bytesBase64Encoded"]))
            self._normalize_image_9x16(raw_path, out_img)
            raw_path.unlink(missing_ok=True)
            return True
        except Exception as exc:
            logger.warning("Gemini Imagen generation failed, falling back: %s", exc)
            return False

    def _collect_archival_pool(self, dossier: dict[str, Any], cache_dir: Path) -> list[Path]:
        urls = list(dossier.get("archival_image_urls") or [])
        if len(urls) < 4:
            urls.extend(self._search_wikimedia_commons(dossier["title"]))

        cache_dir.mkdir(parents=True, exist_ok=True)
        downloaded: list[Path] = []
        seen: set[str] = set()
        for i, u in enumerate(urls, start=1):
            if not u or u in seen:
                continue
            seen.add(u)
            ext = ".png" if ".png" in u.lower() else ".jpg"
            target = cache_dir / f"plate_{i:02d}{ext}"
            try:
                r = self.session.get(u, timeout=12.0)
                if r.status_code == 200 and len(r.content) > 8000:
                    target.write_bytes(r.content)
                    if self._is_valid_image(target):
                        downloaded.append(target)
                if len(downloaded) >= 6:
                    break
            except Exception:
                continue
        return downloaded

    def _search_wikimedia_commons(self, query: str) -> list[str]:
        api = (
            "https://commons.wikimedia.org/w/api.php"
            f"?action=query&generator=search&gsrsearch={quote(query + ' historic')}&gsrnamespace=6"
            "&gsrlimit=6&prop=imageinfo&iiprop=url|mime&iiurlwidth=1280&format=json"
        )
        urls: list[str] = []
        try:
            r = self.session.get(api, timeout=10.0)
            if r.status_code != 200:
                return urls
            pages = r.json().get("query", {}).get("pages", {})
            for page in pages.values():
                infos = page.get("imageinfo") or []
                if not infos:
                    continue
                mime = infos[0].get("mime", "")
                if mime in {"image/jpeg", "image/png"}:
                    u = infos[0].get("thumburl") or infos[0].get("url")
                    if u:
                        urls.append(str(u))
        except Exception:
            pass
        return urls

    @staticmethod
    def _is_valid_image(path: Path) -> bool:
        try:
            out = subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=width,height",
                    "-of",
                    "csv=p=0",
                    str(path),
                ],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            w_s, h_s = out.split(",")[:2]
            return int(w_s) >= 240 and int(h_s) >= 240
        except Exception:
            return False

    def _normalize_image_9x16(self, src: Path, dst: Path) -> None:
        w, h = self.settings.video_width, self.settings.video_height
        vf = (
            f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h},setsar=1"
        )
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(src), "-vf", vf, "-q:v", "2", str(dst)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _compose_archival_9x16(self, src: Path, dst: Path, variant: int) -> bool:
        """Create cinematic vertical 9:16 documentary plates from horizontal/square archival photos."""
        w, h = self.settings.video_width, self.settings.video_height
        grades = [
            "eq=contrast=1.08:brightness=-0.04:saturation=0.72,colorbalance=rs=0.05:gs=0.01:bs=-0.06",
            "eq=contrast=1.12:brightness=-0.05:saturation=0.45,colorbalance=rs=0.04:gs=0.02:bs=-0.04",
            "eq=contrast=1.06:brightness=-0.06:saturation=0.80,colorbalance=rs=-0.04:gs=0.02:bs=0.08",
            "eq=contrast=1.14:brightness=-0.04:saturation=0.55,colorbalance=rs=0.07:gs=0.01:bs=-0.07",
            "eq=contrast=1.08:brightness=-0.05:saturation=0.35,colorbalance=rs=0.02:gs=0.03:bs=0.06",
            "eq=contrast=1.10:brightness=-0.05:saturation=0.65,colorbalance=rs=0.06:gs=0.02:bs=-0.05",
        ]
        # Distinct crop focal regions if archival pool repeats an image
        fg_crops = [
            "scale=960:-2:flags=lanczos",
            "crop=iw*0.72:ih*0.85:iw*0.05:ih*0.08,scale=980:-2:flags=lanczos",
            "crop=iw*0.72:ih*0.85:iw*0.23:ih*0.08,scale=980:-2:flags=lanczos",
            "scale=1080:-2:flags=lanczos",
            "crop=iw*0.78:ih*0.78:iw*0.11:ih*0.11,scale=960:-2:flags=lanczos",
            "scale=940:-2:flags=lanczos",
        ]
        grade = grades[variant % len(grades)]
        fg_op = fg_crops[variant % len(fg_crops)]

        filter_complex = (
            f"[0:v]split=2[bg_in][fg_in];"
            f"[bg_in]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h},gblur=sigma=32,eq=brightness=-0.24:saturation=0.45[bg];"
            f"[fg_in]{fg_op},scale='min(1000,iw)':'min(1220,ih)':force_original_aspect_ratio=decrease,"
            f"{grade},pad=iw+8:ih+8:4:4:color=#C89D54@0.65[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)*0.44,"
            f"vignette=PI/4.5,noise=alls=7:allf=t+u,setsar=1[out]"
        )
        try:
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(src),
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[out]",
                    "-frames:v",
                    "1",
                    "-q:v",
                    "2",
                    str(dst),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return dst.exists() and dst.stat().st_size > 10000
        except Exception as exc:
            logger.debug("Archival composite failed (%s): %s", src.name, exc)
            return False

    def _render_procedural_9x16(self, dst: Path, scene_idx: int, dossier: dict[str, Any]) -> None:
        """Offline atmospheric 1080x1920 historical gradient & film-grain plate."""
        w, h = self.settings.video_width, self.settings.video_height
        palettes = [
            ("#0c1824", "#243b55"),
            ("#1e130c", "#523a28"),
            ("#141e30", "#3a2d47"),
            ("#2b1215", "#4c261c"),
            ("#0f2027", "#2c5364"),
            ("#1c1917", "#44382b"),
        ]
        c1, c2 = palettes[(scene_idx - 1) % len(palettes)]
        seed = (abs(hash(dossier["slug"])) + scene_idx * 17) % 10000
        # Build vertical atmospheric texture gradient + vignette + organic grain using FFmpeg lavfi
        vf = (
            f"gradients=s={w}x{h}:c0={c1}:c1={c2}:x0={w//2}:y0=0:x1={w//2}:y1={h}:nb_colors=2,"
            f"noise=alls=14:allf=t+u:all_seed={seed},"
            f"vignette=PI/3.5,format=yuvj420p"
        )
        try:
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c={c1}:s={w}x{h}:d=1",
                    "-vf",
                    f"geq=r='clip({20 + scene_idx*8}+28*sin(Y/{h}*3.14),0,255)':"
                    f"g='clip({22 + scene_idx*4}+20*sin(Y/{h}*3.14),0,255)':"
                    f"b='clip({34 + (6-scene_idx)*6}+24*cos(X/{w}*3.14),0,255)',"
                    f"noise=alls=12:allf=t+u:all_seed={seed},vignette=PI/3.5",
                    "-frames:v",
                    "1",
                    "-q:v",
                    "2",
                    str(dst),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            # Ultra-safe fallback without gradients/geq if any build lacks it
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c={c1}:s={w}x{h}:d=1",
                    "-vf",
                    f"noise=alls=12:allf=t+u:all_seed={seed},vignette=PI/3.5",
                    "-frames:v",
                    "1",
                    "-q:v",
                    "2",
                    str(dst),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
