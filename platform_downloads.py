from __future__ import annotations

import ipaddress
import logging
import re
import socket
import time
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger(__name__)
PLATFORM_SHORTLINK_HOSTS = {"fb.watch", "vm.tiktok.com", "vt.tiktok.com"}
SUPPORTED_VIDEO_QUALITIES = ("1080", "720", "480", "360")
DEFAULT_VIDEO_QUALITY = "720"
SUPPORTED_AUDIO_QUALITIES = ("320", "192", "128")
DEFAULT_AUDIO_QUALITY = "192"
PLATFORM_HOST_HINTS = {
    "facebook.com", "fb.com", "fb.watch", "youtube.com", "youtu.be",
    "youtube-nocookie.com", "instagram.com", "instagr.am",
    "tiktok.com", "twitter.com", "x.com", "reddit.com", "twitch.tv",
}
INSTAGRAM_HOSTS = {"instagram.com", "www.instagram.com", "instagr.am"}
YOUTUBE_PUBLIC_CLIENTS = ("mweb", "android_vr", "android", "tv_embedded", "mediaconnect")
CNV_ORIGIN = "https://frame.y2meta-uk.com"
CNV_KEY_URL = "https://cnv.cx/v2/sanity/key"
CNV_CONVERTER_URL = "https://cnv.cx/v2/converter"


def is_youtube_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").rstrip(".").lower()
    return (
        host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")
        or host == "youtube-nocookie.com" or host.endswith(".youtube-nocookie.com")
    )


def is_facebook_url(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").rstrip(".").lower()
    except ValueError:
        return False
    return (
        host == "fb.watch" or host.endswith(".fb.watch")
        or host == "facebook.com" or host.endswith(".facebook.com")
        or host == "fb.com" or host.endswith(".fb.com")
    )


def is_instagram_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").rstrip(".").lower()
    return host in INSTAGRAM_HOSTS or host.endswith(".instagram.com") or host.endswith(".instagr.am")


def _youtube_video_id(url: str) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").rstrip(".").lower()
    if host == "youtu.be":
        candidate = parts.path.lstrip("/").split("/")[0]
        return candidate or None
    if parts.query:
        from urllib.parse import parse_qs

        value = parse_qs(parts.query).get("v")
        if value and value[0]:
            return value[0]
    segments = [item for item in parts.path.split("/") if item]
    for index, segment in enumerate(segments):
        if segment in ("shorts", "embed", "live") and index + 1 < len(segments):
            return segments[index + 1]
    return None


def _safe_media_name(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^\w\s()\[\].-]", "", value or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return (cleaned[:160] or fallback)


def normalize_video_quality(value: str | int | None) -> str:
    """Return a supported maximum video height; unknown values use 720p."""
    quality = str(value or DEFAULT_VIDEO_QUALITY).strip().lower().removesuffix("p")
    return quality if quality in SUPPORTED_VIDEO_QUALITIES else DEFAULT_VIDEO_QUALITY


def normalize_audio_quality(value: str | int | None) -> str:
    """Return a supported MP3 bitrate in kbps; unknown values use 192 kbps."""
    quality = str(value or DEFAULT_AUDIO_QUALITY).strip().lower().removesuffix("kbps")
    return quality if quality in SUPPORTED_AUDIO_QUALITIES else DEFAULT_AUDIO_QUALITY


def _format_selector(video_quality: str) -> str:
    height = int(normalize_video_quality(video_quality))
    return (
        f"bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/"
        f"best[height<={height}][ext=mp4]/"
        f"bestvideo[height<={height}]+bestaudio/best[height<={height}]/best"
    )


def _is_format_unavailable_error(error: Exception | str) -> bool:
    message = str(error).lower()
    return "requested format is not available" in message or "requested format not available" in message


def _cnv_youtube_download(
    url: str,
    folder: Path,
    *,
    max_bytes: int | None,
    max_duration_seconds: int,
    video_quality: str = DEFAULT_VIDEO_QUALITY,
    progress_hook=None,
    is_cancelled=None,
) -> Path:
    """Download a public YouTube video through the public cnv.cx converter.

    The same public conversion service is used by the working WhatsApp bot
    base (webmiku-md): it resolves the media on its own network, so it keeps
    working when YouTube throttles direct yt-dlp access from data-center
    IPs. No cookies, login or access-control bypass is involved.
    """
    import requests

    video_id = _youtube_video_id(url)
    if not video_id or len(video_id) != 11:
        raise ValueError("No se pudo identificar el ID del video de YouTube.")

    headers = {"User-Agent": "Mozilla/5.0", "Origin": CNV_ORIGIN, "Accept": "application/json"}
    key_response = requests.get(f"{CNV_KEY_URL}?id={video_id}", headers=headers, timeout=20)
    key_response.raise_for_status()
    key = key_response.json().get("key")
    if not key:
        raise ValueError("El servicio de descarga no emitió la clave temporal.")

    started_at = time.monotonic()
    body = {
        "link": url,
        "format": "mp4",
        "videoQuality": normalize_video_quality(video_quality),
        "filenameStyle": "pretty",
    }
    converted = requests.post(
        CNV_CONVERTER_URL,
        data=body,
        headers={**headers, "key": key},
        timeout=60,
    )
    converted.raise_for_status()
    payload = converted.json()
    if payload.get("error"):
        raise ValueError(str(payload.get("errorMsg") or "El servicio de descarga rechazó el video."))
    direct = payload.get("url") or ""
    if not direct.startswith("http"):
        raise ValueError("El servicio de descarga no devolvió un archivo.")

    suggested_name = _safe_media_name(payload.get("filename") or "", video_id)
    if not suggested_name.lower().endswith(".mp4"):
        suggested_name = f"{suggested_name}.mp4"
    target = folder / suggested_name

    received = 0
    with requests.get(
        direct,
        headers={"User-Agent": "Mozilla/5.0", "Referer": f"{CNV_ORIGIN}/"},
        stream=True,
        timeout=(30, 120),
    ) as response:
        response.raise_for_status()
        total = int(response.headers.get("content-length") or 0)
        if max_bytes and total > max_bytes:
            raise ValueError(f"El vídeo supera el límite de {max_bytes} bytes.")
        with target.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1 << 20):
                if is_cancelled and is_cancelled():
                    raise ValueError("Descarga cancelada.")
                if max_duration_seconds > 0 and time.monotonic() - started_at > max_duration_seconds:
                    raise ValueError("Se agotó el tiempo máximo de descarga.")
                if not chunk:
                    continue
                received += len(chunk)
                if max_bytes and received > max_bytes:
                    raise ValueError(f"El vídeo supera el límite de {max_bytes} bytes.")
                handle.write(chunk)
                if progress_hook:
                    progress_hook(received, total)
    if received <= 0:
        target.unlink(missing_ok=True)
        raise ValueError("El servicio de descarga devolvió un archivo vacío.")
    return target


@lru_cache(maxsize=512)
def _matching_platform_extractor(url: str):
    """Return a yt-dlp extractor for a platform page, excluding its catch-all IE."""
    try:
        from yt_dlp.extractor import gen_extractor_classes
    except ImportError as exc:  # pragma: no cover - covered by deployment dependency
        raise RuntimeError("Falta yt-dlp; instala las dependencias del bot.") from exc

    for extractor_class in gen_extractor_classes():
        try:
            if extractor_class.ie_key() == "Generic":
                continue
            if extractor_class.suitable(url):
                return extractor_class.ie_key()
        except Exception:
            continue
    return None


def is_supported_platform_url(url: str) -> bool:
    """Whether yt-dlp has a site-specific extractor for this URL."""
    if _matching_platform_extractor(url) is not None:
        return True
    host = (urlsplit(url).hostname or "").rstrip(".").lower()
    return any(host == domain or host.endswith("." + domain) for domain in PLATFORM_HOST_HINTS)


def is_play_store_page(url: str) -> bool:
    """Return whether URL is an app listing, not a direct APK resource."""
    parts = urlsplit(url)
    host = (parts.hostname or "").rstrip(".").lower()
    return host == "play.google.com" and parts.path.rstrip("/").startswith("/store/apps/details")


def _check_public_dns_target(url: str) -> None:
    """Reject private/local targets before handing a platform URL to yt-dlp."""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("Solo se admiten enlaces HTTP/HTTPS válidos.")
    host = parts.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("No se admiten hosts locales.")
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        try:
            addresses = socket.getaddrinfo(
                host,
                parts.port or (443 if parts.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except OSError as exc:
            raise ValueError("No se pudo validar el host del enlace.") from exc
        resolved = {ipaddress.ip_address(item[4][0].split("%", 1)[0]) for item in addresses}
        if not resolved or any(not address.is_global for address in resolved):
            raise ValueError("El enlace resuelve a una dirección privada o no pública.")
    else:
        if not address.is_global:
            raise ValueError("No se admiten direcciones IP privadas.")


def download_platform_video(
    url: str,
    output_dir: str | Path,
    *,
    max_bytes: int | None,
    max_duration_seconds: int = 24 * 60 * 60,
    video_quality: str = DEFAULT_VIDEO_QUALITY,
    audio_only: bool = False,
    audio_quality: str = DEFAULT_AUDIO_QUALITY,
    progress_hook=None,
    is_cancelled=None,
) -> tuple[Path, str, int]:
    """Download public media through yt-dlp and return (path, name, size).

    The caller owns and must remove output_dir after uploading the returned file.
    Only publicly accessible content is supported. This function never loads
    cookies or tries to bypass login, private-post, DRM, or platform restrictions.
    """
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.utils import DownloadError
    except ImportError as exc:  # pragma: no cover - covered by deployment dependency
        raise RuntimeError("Falta yt-dlp; instala las dependencias del bot.") from exc

    if not is_supported_platform_url(url):
        raise ValueError("La plataforma de este enlace no está soportada por yt-dlp.")
    _check_public_dns_target(url)
    selected_quality = normalize_video_quality(video_quality)
    selected_audio_quality = normalize_audio_quality(audio_quality)

    folder = Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    started_at = time.monotonic()

    # YouTube suele bloquear las IPs de data-center con las que trabaja
    # yt-dlp ("Sign in to confirm you're not a bot"), incluso con videos
    # públicos. El conversor público cnv.cx resuelve el video en su propia
    # red y sigue funcionando, así que se intenta primero y yt-dlp queda
    # como respaldo.
    if is_youtube_url(url) and not audio_only:
        try:
            cnv_path = _cnv_youtube_download(
                url,
                folder,
                max_bytes=max_bytes,
                max_duration_seconds=max_duration_seconds,
                video_quality=selected_quality,
                progress_hook=progress_hook,
                is_cancelled=is_cancelled,
            )
            size = cnv_path.stat().st_size
            if size > 0:
                return cnv_path, cnv_path.name, size
            cnv_path.unlink(missing_ok=True)
        except Exception as cnv_error:
            if is_cancelled and is_cancelled():
                raise RuntimeError("Descarga cancelada.") from cnv_error
            log.warning("Ruta cnv.cx falló para %s: %s", url, cnv_error)
            for stale in folder.iterdir():
                if stale.is_file():
                    stale.unlink(missing_ok=True)

    def check_progress(data):
        if max_duration_seconds > 0 and time.monotonic() - started_at > max_duration_seconds:
            raise DownloadError("Se agotó el tiempo máximo de descarga.")
        if is_cancelled and is_cancelled():
            raise DownloadError("Descarga cancelada.")
        downloaded = int(data.get("downloaded_bytes") or 0)
        if max_bytes and downloaded > max_bytes:
            raise DownloadError(f"El archivo supera el límite de {max_bytes} bytes.")
        if progress_hook and data.get("status") == "downloading":
            total = int(data.get("total_bytes") or data.get("total_bytes_estimate") or 0)
            progress_hook(downloaded, total)

    base_options = {
        "outtmpl": str(folder / "%(title).160B [%(id)s].%(ext)s"),
        "noplaylist": True,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "concurrent_fragment_downloads": 4,
        "extractor_retries": 2,
        "progress_hooks": [check_progress],
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "cachedir": False,
        "writeinfojson": False,
        "writethumbnail": False,
        # YouTube actualmente requiere ejecutar el desafío JavaScript para
        # resolver firmas y formatos. Docker instala Node.js y yt-dlp-ejs.
        "js_runtimes": {"node": {}},
        # Instagram increasingly serves different metadata to generic HTTP
        # clients. curl-cffi is an optional yt-dlp dependency installed by the
        # deployment and lets the extractor use a normal browser TLS profile.
        "impersonate": "chrome",
    }
    if audio_only:
        base_options["format"] = "bestaudio/best"
        base_options["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": selected_audio_quality,
        }]
    else:
        # Prefer MP4; ffmpeg merges separate video/audio streams where needed.
        base_options["format"] = _format_selector(selected_quality)
        base_options["merge_output_format"] = "mp4"
    if max_bytes:
        base_options["max_filesize"] = max_bytes
    try:
        with YoutubeDL(base_options) as downloader:
            downloader.extract_info(url, download=True)
    except DownloadError as exc:
        if is_cancelled and is_cancelled():
            raise RuntimeError("Descarga cancelada.") from exc
        message = str(exc).strip()
        lowered = message.lower()
        if not audio_only and _is_format_unavailable_error(message):
            # Instagram and some other extractors expose formats without reliable
            # height/container metadata. Preserve the requested selector first;
            # if it matches nothing, let yt-dlp choose the available rendition.
            fallback_options = dict(base_options)
            fallback_options["format"] = "best"
            try:
                with YoutubeDL(fallback_options) as downloader:
                    downloader.extract_info(url, download=True)
            except DownloadError as fallback_exc:
                message = str(fallback_exc).strip()
                lowered = message.lower()
            else:
                message = None
        restricted_markers = (
            "sign in", "not a bot", "login required", "private video",
            "members-only", "members only",
        )
        host = (urlsplit(url).hostname or "").rstrip(".").lower()
        is_youtube_host = host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")
        # YouTube may block the default web client on a data-center IP even
        # for public videos. Try public clients that do not require cookies or
        # access-control bypasses before reporting the block to the user.
        should_retry_youtube = is_youtube_host and (
            "403" in lowered or any(marker in lowered for marker in restricted_markers)
        )
        if should_retry_youtube:
            for client in YOUTUBE_PUBLIC_CLIENTS:
                retry_options = dict(base_options)
                retry_options["extractor_args"] = {"youtube": {"player_client": [client]}}
                try:
                    with YoutubeDL(retry_options) as downloader:
                        downloader.extract_info(url, download=True)
                except DownloadError as retry_exc:
                    message = str(retry_exc).strip()
                    lowered = message.lower()
                    continue
                else:
                    message = None
                    break
        if message is not None:
            if is_instagram_url(url) and "empty media response" in lowered:
                raise ValueError(
                    "Instagram no entregó los datos multimedia de esta publicación. "
                    "Comprueba que sea pública y visible sin iniciar sesión; "
                    "Instagram no permite descargar publicaciones privadas o bloqueadas sin autorización."
                ) from exc
            if any(marker in lowered for marker in restricted_markers):
                raise ValueError(
                    "YouTube bloqueó esta descarga desde el servidor. "
                    "El video puede ser público, pero requiere otra red o cookies "
                    "de una sesión autorizada; el bot no usa cookies ni intenta eludir "
                    "controles de acceso."
                ) from exc
            raise ValueError(message[:300] or "No se pudo descargar el enlace público.") from exc

    candidates = [
        path for path in folder.iterdir()
        if path.is_file() and not path.name.endswith((".part", ".ytdl"))
    ]
    if not candidates:
        raise ValueError("La plataforma no produjo ningún archivo descargable.")
    if len(candidates) > 1:
        # No playlists are requested; choose the largest completed media object
        # if a site happens to leave a sidecar behind despite disabled metadata.
        candidates.sort(key=lambda path: path.stat().st_size, reverse=True)
    video_path = candidates[0]
    size = video_path.stat().st_size
    if size <= 0:
        raise ValueError("La plataforma devolvió un archivo vacío.")
    if max_bytes and size > max_bytes:
        raise ValueError(f"El archivo supera el límite de {max_bytes} bytes.")
    return video_path, video_path.name, size
