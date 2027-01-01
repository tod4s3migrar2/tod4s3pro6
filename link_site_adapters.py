from __future__ import annotations

"""Public-link adapters used by the download pipeline.

These adapters deliberately use no saved account cookies, credentials, DRM
bypass, CAPTCHA solving, or private-post access. They are a fresh implementation
of the public-link behaviors requested from the user-provided reference bot.
"""

import ipaddress
import json
import re
import socket
import time
from email.message import Message
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

MEDIAFIRE_DOMAIN = "mediafire.com"
TERABOX_DOMAINS = {
    "terabox.com", "terabox.app", "teraboxapp.com", "1024terabox.com",
    "1024tera.com", "mirrobox.com", "nephobox.com", "freeterabox.com",
    "momerybox.com", "teraboxlink.com", "terasharelink.com",
    "teraboxshare.com", "4funbox.com", "tibibox.com", "terabox.club",
    "dubox.com",
}
TERABOX_BASES = (
    "https://www.terabox.com",
    "https://www.1024terabox.com",
    "https://www.terabox.app",
    "https://www.1024tera.com",
)
REDIRECTS = {301, 302, 303, 307, 308}
MEDIA_EXTENSIONS = {
    ".mp4", ".m4v", ".mkv", ".mov", ".webm", ".avi", ".ts", ".m3u8",
    ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac",
    ".zip", ".rar", ".7z", ".tar", ".gz", ".apk", ".xapk", ".apks",
    ".pdf", ".jpg", ".jpeg", ".png", ".webp",
}


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").rstrip(".").lower()
    except ValueError:
        return ""


def is_mediafire_url(url: str) -> bool:
    host = _host(url)
    return host == MEDIAFIRE_DOMAIN or host.endswith("." + MEDIAFIRE_DOMAIN)


def is_terabox_url(url: str) -> bool:
    host = _host(url)
    return any(host == domain or host.endswith("." + domain) for domain in TERABOX_DOMAINS)


def is_special_site_url(url: str) -> bool:
    return is_mediafire_url(url) or is_terabox_url(url)


def _validate_public_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValueError("Solo se admiten enlaces HTTP/HTTPS válidos.")
    if parts.username is not None or parts.password is not None:
        raise ValueError("No se admiten credenciales dentro del enlace.")
    host = parts.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("No se admiten direcciones locales.")
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        try:
            addresses = socket.getaddrinfo(
                host, parts.port or (443 if parts.scheme.lower() == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except OSError as exc:
            raise ValueError("No se pudo validar el host del enlace.") from exc
        ips = {ipaddress.ip_address(item[4][0].split("%", 1)[0]) for item in addresses}
        if not ips or any(not item.is_global for item in ips):
            raise ValueError("El enlace resuelve a una dirección privada o no pública.")
    else:
        if not ip.is_global:
            raise ValueError("No se admiten direcciones IP privadas.")


def _new_session(user_agent: str):
    import requests

    session = requests.Session()
    session.trust_env = False
    session.headers.update({"User-Agent": user_agent, "Accept": "*/*"})
    return session


def _request(session, method: str, url: str, *, timeout=30, stream=False,
             headers=None, data=None, params=None, json_body=None,
             trusted_hosts: set[str] | None = None):
    current = url
    for attempt in range(6):
        _validate_public_url(current)
        host = _host(current)
        if trusted_hosts and not any(host == d or host.endswith("." + d) for d in trusted_hosts):
            raise ValueError("El sitio devolvió un destino externo no permitido.")
        response = session.request(
            method, current, allow_redirects=False, timeout=timeout, stream=stream,
            headers=headers, data=data, params=params, json=json_body,
        )
        if response.status_code not in REDIRECTS:
            return response, current
        location = response.headers.get("Location")
        response.close()
        if not location or attempt == 5:
            raise ValueError("El enlace tiene demasiadas redirecciones.")
        current = urljoin(current, location)
        # POST redirects that change to GET are treated like browser navigation.
        if method.upper() == "POST" and response.status_code in (301, 302, 303):
            method, data, json_body = "GET", None, None
            params = None
    raise ValueError("No se pudo resolver la redirección del enlace.")


def _clean_name(value: str | None, fallback: str) -> str:
    name = (value or "").replace("\\", "/").split("/")[-1]
    name = "".join(c for c in name if c.isprintable() and c not in "\r\n\0").strip(" .")
    name = re.sub(r'[<>:"|?*]', "_", name)[:160]
    return name or fallback


def _filename_from_response(response, final_url: str, fallback: str) -> str:
    disposition = response.headers.get("Content-Disposition", "")
    filename = None
    if disposition:
        message = Message()
        message["content-disposition"] = disposition
        filename = message.get_filename()
    if not filename:
        filename = unquote(urlsplit(final_url).path.rsplit("/", 1)[-1])
    return _clean_name(filename, fallback)


def _download_url(session, url: str, folder: Path, *, max_bytes: int | None,
                  max_duration_seconds: int, progress_hook=None, is_cancelled=None,
                  referer: str | None = None, fallback_name: str = "archivo.bin",
                  trusted_hosts: set[str] | None = None) -> tuple[Path, str, int]:
    started = time.monotonic()
    headers = {"Referer": referer} if referer else None
    response, final_url = _request(
        session, "GET", url, timeout=(30, 120), stream=True, headers=headers,
        trusted_hosts=trusted_hosts,
    )
    try:
        if response.status_code < 200 or response.status_code >= 300:
            raise ValueError(f"El servidor de descarga respondió HTTP {response.status_code}.")
        content_type = (response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type in {"text/html", "application/xhtml+xml"}:
            raise ValueError("El sitio devolvió otra página web en vez del archivo.")
        total = int(response.headers.get("Content-Length") or 0)
        if max_bytes and total > max_bytes:
            raise ValueError(f"El archivo supera el máximo permitido de {max_bytes} bytes.")
        filename = _filename_from_response(response, final_url, fallback_name)
        target = folder / filename
        received = 0
        with target.open("wb") as output:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if is_cancelled and is_cancelled():
                    raise ValueError("Descarga cancelada.")
                if max_duration_seconds > 0 and time.monotonic() - started > max_duration_seconds:
                    raise ValueError("Se agotó el tiempo máximo de descarga.")
                if not chunk:
                    continue
                received += len(chunk)
                if max_bytes and received > max_bytes:
                    raise ValueError(f"El archivo supera el máximo permitido de {max_bytes} bytes.")
                output.write(chunk)
                if progress_hook:
                    progress_hook(received, total)
        if received <= 0:
            target.unlink(missing_ok=True)
            raise ValueError("El archivo llegó vacío.")
        return target, filename, received
    except Exception:
        try:
            if "target" in locals():
                target.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        response.close()


def _read_page(response, limit: int = 4 * 1024 * 1024) -> str:
    chunks, total = [], 0
    for chunk in response.iter_content(chunk_size=64 * 1024):
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise ValueError("La página de descarga es demasiado grande para analizarla.")
        chunks.append(chunk)
    encoding = response.encoding or "utf-8"
    return b"".join(chunks).decode(encoding, "replace")


class _MediaFireParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.download_links: list[str] = []
        self.file_links: list[str] = []
        self._anchor = ""
        self._anchor_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        attr = {key.lower(): (value or "") for key, value in attrs}
        href = attr.get("href", "")
        if tag == "a":
            self._anchor = href
            self._anchor_text = []
            ident = (attr.get("id", "") + " " + attr.get("class", "")).lower()
            if "downloadbutton" in ident or "download" in (attr.get("aria-label", "").lower()):
                if href:
                    self.download_links.append(href)
            if "/file/" in href:
                self.file_links.append(href)
        for value in attr.values():
            if value and re.search(r"https?://download\d+\.mediafire\.com/", value, re.I):
                self.download_links.append(value)

    def handle_data(self, data):
        if self._anchor:
            self._anchor_text.append(data)

    def handle_endtag(self, tag):
        if tag == "a":
            if self._anchor and any(word in " ".join(self._anchor_text).lower() for word in ("download", "descargar")):
                self.download_links.append(self._anchor)
            self._anchor = ""
            self._anchor_text = []


def _mediafire_direct(session, page_url: str) -> tuple[str, str]:
    allowed = {MEDIAFIRE_DOMAIN}
    response, final_url = _request(
        session, "GET", page_url, timeout=30, stream=True, trusted_hosts=allowed,
    )
    try:
        if response.status_code in (404, 410):
            raise ValueError("Ese archivo de MediaFire ya no existe o fue retirado.")
        if response.status_code >= 400:
            raise ValueError(f"MediaFire respondió HTTP {response.status_code}.")
        page = _read_page(response)
    finally:
        response.close()
    lower = page.lower()
    if 'name="downloadp"' in lower or "form_password" in lower or "password_protected\":true" in lower:
        raise ValueError("Ese enlace de MediaFire está protegido con contraseña.")
    parser = _MediaFireParser()
    try:
        parser.feed(page)
    except Exception:
        pass
    direct = ""
    for raw in parser.download_links:
        candidate = urljoin(final_url, unescape(raw).replace("\\/", "/"))
        if re.match(r"https?://download\d+\.mediafire\.com/", candidate, re.I):
            direct = candidate
            break
    filename = _clean_name(unquote(urlsplit(final_url).path.rsplit("/", 1)[-1]), "mediafire.bin")
    if not direct:
        token_match = re.search(r"security_token\s*[:=]\s*['\"]([^'\"]+)['\"]", page, re.I)
        if token_match:
            api = "https://www.mediafire.com/download_link.php"
            result, _ = _request(
                session, "POST", api, timeout=25,
                headers={"X-Requested-With": "XMLHttpRequest", "Referer": final_url},
                data={"security_token": token_match.group(1)}, trusted_hosts=allowed,
            )
            try:
                payload = result.json()
                direct = str(payload.get("download_url") or "")
                filename = _clean_name(str(payload.get("filename") or filename), filename)
            except Exception:
                direct = ""
            finally:
                result.close()
    if not direct:
        if re.search(r"captcha|verify|security check|too many requests", lower):
            raise ValueError("MediaFire pide una verificación; no se intenta saltar el CAPTCHA.")
        folder_links = list(dict.fromkeys(urljoin(final_url, unescape(link)) for link in parser.file_links))
        if len(folder_links) == 1 and folder_links[0] != final_url:
            return _mediafire_direct(session, folder_links[0])
        if len(folder_links) > 1:
            raise ValueError("La carpeta de MediaFire contiene varios archivos; pega el enlace directo del archivo que quieres.")
        raise ValueError("MediaFire no ofreció un enlace público directo para este archivo.")
    _validate_public_url(direct)
    if not is_mediafire_url(direct):
        raise ValueError("MediaFire devolvió un destino de descarga no permitido.")
    return direct, filename


def _download_mediafire(url: str, folder: Path, *, max_bytes: int | None,
                        max_duration_seconds: int, progress_hook=None,
                        is_cancelled=None) -> tuple[Path, str, int]:
    session = _new_session("Mozilla/5.0 (compatible; LinkDownloader/1.0)")
    direct, filename = _mediafire_direct(session, url)
    return _download_url(
        session, direct, folder, max_bytes=max_bytes,
        max_duration_seconds=max_duration_seconds, progress_hook=progress_hook,
        is_cancelled=is_cancelled, referer=url, fallback_name=filename,
        trusted_hosts={MEDIAFIRE_DOMAIN},
    )


def _terabox_share_code(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    surl = (query.get("surl") or [""])[0].strip()
    pwd = (query.get("pwd") or [""])[0].strip()
    if not surl:
        path_parts = [item for item in parts.path.split("/") if item]
        if len(path_parts) >= 2 and path_parts[0].lower() == "s":
            surl = path_parts[1]
            if surl.startswith("1") and len(surl) > 1:
                surl = surl[1:]
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", surl):
        raise ValueError("El enlace de TeraBox no contiene un código público válido.")
    return surl, pwd


def _terabox_info(session, surl: str) -> dict:
    last_error = None
    for base in TERABOX_BASES:
        page_url = f"{base}/sharing/link?surl={quote(surl)}"
        try:
            response, final_url = _request(session, "GET", page_url, timeout=25, stream=True)
            try:
                if response.status_code >= 400:
                    last_error = response.status_code
                    continue
                text = _read_page(response)
            finally:
                response.close()
        except Exception as exc:
            last_error = exc
            continue
        def grab(pattern: str) -> str:
            match = re.search(pattern, text)
            return match.group(1) if match else ""
        shareid = grab(r'"shareid"\s*:\s*"?(\d+)')
        uk = grab(r'"uk"\s*:\s*"?(\d+)')
        sign = grab(r'"sign"\s*:\s*"([0-9a-fA-F]+)"')
        timestamp = grab(r'"timestamp"\s*:\s*"?(\d+)')
        token_match = re.search(r'jsToken(?:%20|\s)*%3D(?:%20|\s)*a%7D;fn%28%22([0-9A-Fa-f]+)', text, re.I)
        if not token_match:
            token_match = re.search(r'jsToken\s*=\s*["\']([0-9A-Fa-f]+)', text, re.I)
        js_token = unquote(token_match.group(1)) if token_match else ""
        if shareid and shareid != "0" and uk and sign:
            return {
                "base": base, "page": final_url, "shareid": shareid,
                "uk": uk, "sign": sign, "timestamp": timestamp,
                "jsToken": js_token,
                "has_pwd": bool(re.search(r'"(?:hasPassword|isPassword|pwd)"\s*:\s*(?:1|true)', text, re.I)),
            }
    if last_error in (404, 410):
        raise ValueError("Ese enlace de TeraBox ya no existe o venció.")
    raise ValueError("TeraBox no respondió con metadatos públicos; puede pedir iniciar sesión o verificación.")


def _terabox_single_file(session, info: dict, surl: str) -> dict:
    files = []
    for shorturl in (surl, "1" + surl):
        params = {
            "app_id": "250528", "web": "1", "channel": "dubox",
            "clienttype": "0", "shorturl": shorturl, "dir": "/",
            "page": "1", "num": "100", "order": "time", "desc": "1",
            "root": "1", "scene": "",
        }
        response, _ = _request(
            session, "GET", info["base"] + "/share/list", timeout=25,
            headers={"Referer": info["page"], "X-Requested-With": "XMLHttpRequest"},
            params=params,
        )
        try:
            data = response.json()
        except Exception:
            data = {}
        finally:
            response.close()
        if int(data.get("errno") or 0) == 0:
            files = data.get("list") or []
            break
    files = [item for item in files if str(item.get("isdir")) != "1"]
    if not files:
        raise ValueError("TeraBox no encontró archivos públicos en ese enlace.")
    if len(files) > 1:
        videos = [item for item in files if str(item.get("category")) == "1"]
        if len(videos) == 1:
            return videos[0]
        names = ", ".join(_clean_name(str(item.get("server_filename") or "archivo"), "archivo") for item in files[:4])
        raise ValueError("Ese enlace de TeraBox contiene varios archivos (" + names + "); envía un enlace compartido a un solo archivo.")
    return files[0]


def _terabox_direct(session, info: dict, file_id: str) -> str:
    params = {
        "shareid": info["shareid"], "sign": info["sign"],
        "timestamp": info["timestamp"], "fid_list": json.dumps([str(file_id)]),
        "uk": info["uk"], "primaryid": info["shareid"],
        "scene": "purchased_list", "product": "share", "nozip": "0",
        "app_id": "250528", "web": "1", "channel": "dubox", "clienttype": "0",
    }
    response, _ = _request(
        session, "GET", info["base"] + "/share/download", timeout=25,
        headers={"Referer": info["page"], "X-Requested-With": "XMLHttpRequest"},
        params=params,
    )
    try:
        data = response.json()
    except Exception:
        data = {}
    finally:
        response.close()
    errno = int(data.get("errno") or 0)
    direct = str(data.get("dlink") or "")
    if errno == 400310 or errno == 400141:
        raise ValueError("TeraBox pide verificación para este archivo; no se intenta saltar CAPTCHA ni controles de acceso.")
    if errno != 0 or not direct:
        raise ValueError("TeraBox no entregó un enlace directo público para este archivo.")
    _validate_public_url(direct)
    return direct


def _download_terabox(url: str, folder: Path, *, max_bytes: int | None,
                      max_duration_seconds: int, progress_hook=None,
                      is_cancelled=None) -> tuple[Path, str, int]:
    surl, pwd = _terabox_share_code(url)
    session = _new_session("Mozilla/5.0 (compatible; LinkDownloader/1.0)")
    info = _terabox_info(session, surl)
    if info["has_pwd"]:
        if not pwd:
            raise ValueError("Ese enlace de TeraBox está protegido con código; pega el enlace completo que incluye ?pwd=... .")
        raise ValueError("TeraBox no aceptó el código de este enlace en modo público; no se inicia sesión ni se elude la protección.")
    item = _terabox_single_file(session, info, surl)
    filename = _clean_name(str(item.get("server_filename") or "terabox.bin"), "terabox.bin")
    direct = _terabox_direct(session, info, str(item.get("fs_id") or ""))
    return _download_url(
        session, direct, folder, max_bytes=max_bytes,
        max_duration_seconds=max_duration_seconds, progress_hook=progress_hook,
        is_cancelled=is_cancelled, referer=info["page"], fallback_name=filename,
    )


class _MediaPageParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.candidates: dict[str, int] = {}
        self.follow: dict[str, int] = {}
        self._anchor = ""
        self._anchor_text: list[str] = []

    def _add_candidate(self, raw: str, hint: str = "") -> None:
        raw = unescape((raw or "").replace("\\/", "/")).strip()
        if not raw or raw.startswith(("data:", "javascript:", "mailto:", "blob:", "#")):
            return
        url = urljoin(self.base_url, raw)
        if urlsplit(url).scheme not in {"http", "https"}:
            return
        ext = Path(urlsplit(url).path).suffix.lower()
        if ext in MEDIA_EXTENSIONS:
            self.candidates[url] = max(self.candidates.get(url, 0), 100 if hint == "media" else 70)

    def handle_starttag(self, tag, attrs):
        attr = {key.lower(): (value or "") for key, value in attrs}
        if tag == "a":
            self._anchor = attr.get("href", "")
            self._anchor_text = []
        if tag in {"video", "audio", "source"}:
            self._add_candidate(attr.get("src", ""), "media")
        if tag == "meta":
            prop = (attr.get("property") or attr.get("name") or "").lower()
            if prop in {"og:video", "og:video:url", "og:video:secure_url", "twitter:player:stream", "og:audio"}:
                self._add_candidate(attr.get("content", ""), "media")
        for key in ("data-src", "data-video", "data-file", "data-url", "data-download", "data-href"):
            self._add_candidate(attr.get(key, ""), "media")

    def handle_data(self, data):
        if self._anchor:
            self._anchor_text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._anchor:
            raw = self._anchor
            text = " ".join(self._anchor_text).lower()
            url = urljoin(self.base_url, unescape(raw))
            if Path(urlsplit(url).path).suffix.lower() in MEDIA_EXTENSIONS:
                self._add_candidate(url, "media")
            elif any(word in text.lower() for word in ("download", "descargar", "archivo", "video", "file")):
                self.follow[url] = max(self.follow.get(url, 0), 20)
            self._anchor, self._anchor_text = "", []


def _page_candidates(text: str, page_url: str) -> tuple[list[str], list[str]]:
    parser = _MediaPageParser(page_url)
    try:
        parser.feed(text)
    except Exception:
        pass
    pattern = r"https?://[^\s\"'<>\\]+?\.(?:" + "|".join(re.escape(ext[1:]) for ext in MEDIA_EXTENSIONS) + r")(?:\?[^\s\"'<>\\]*)?"
    for match in re.finditer(pattern, text.replace("\\/", "/"), re.I):
        parser._add_candidate(match.group(0), "media")
    candidates = [url for url, _ in sorted(parser.candidates.items(), key=lambda item: -item[1])]
    follows = [url for url, _ in sorted(parser.follow.items(), key=lambda item: -item[1])]
    return candidates[:12], follows[:12]


def download_public_page_media(url: str, output_dir: str | Path, *,
                               max_bytes: int | None,
                               max_duration_seconds: int = 24 * 60 * 60,
                               progress_hook=None, is_cancelled=None) -> tuple[Path, str, int]:
    """Resolve an openly accessible page to a single media/file URL and download it.

    Uses bounded HTML crawling (at most 10 pages and 2 hops), public DNS checks,
    and yt-dlp only for site-specific public extractors. Ambiguous multi-file
    pages are not guessed; send a direct file link instead.
    """
    if is_special_site_url(url):
        return download_special_site(
            url, output_dir, max_bytes=max_bytes,
            max_duration_seconds=max_duration_seconds,
            progress_hook=progress_hook, is_cancelled=is_cancelled,
        )
    folder = Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    session = _new_session("Mozilla/5.0 (compatible; LinkDownloader/1.0)")
    queue = [(url, 0)]
    visited: set[str] = set()
    last_error: Exception | None = None
    pages = 0
    while queue and pages < 10:
        if is_cancelled and is_cancelled():
            raise ValueError("Descarga cancelada.")
        page_url, depth = queue.pop(0)
        if page_url in visited:
            continue
        visited.add(page_url)
        pages += 1
        response, final_url = _request(session, "GET", page_url, timeout=30, stream=True)
        try:
            if response.status_code < 200 or response.status_code >= 300:
                last_error = ValueError(f"La página respondió HTTP {response.status_code}.")
                continue
            ctype = (response.headers.get("Content-Type") or "").split(";", 1)[0].lower()
            if ctype not in {"text/html", "application/xhtml+xml"}:
                filename = _filename_from_response(response, final_url, "archivo.bin")
                response.close()
                direct_session = _new_session("Mozilla/5.0 (compatible; LinkDownloader/1.0)")
                return _download_url(
                    direct_session, final_url, folder, max_bytes=max_bytes,
                    max_duration_seconds=max_duration_seconds,
                    progress_hook=progress_hook, is_cancelled=is_cancelled,
                    fallback_name=filename,
                )
            text = _read_page(response)
        finally:
            response.close()
        candidates, follows = _page_candidates(text, final_url)
        for candidate in candidates:
            if is_cancelled and is_cancelled():
                raise ValueError("Descarga cancelada.")
            try:
                if is_special_site_url(candidate):
                    return download_special_site(
                        candidate, folder, max_bytes=max_bytes,
                        max_duration_seconds=max_duration_seconds,
                        progress_hook=progress_hook, is_cancelled=is_cancelled,
                    )
                # Let the already configured yt-dlp extractors handle embedded
                # pages on supported services; do not use cookies or auth.
                try:
                    from platform_downloads import is_supported_platform_url, download_platform_video
                    if is_supported_platform_url(candidate):
                        return download_platform_video(
                            candidate, folder, max_bytes=max_bytes,
                            max_duration_seconds=max_duration_seconds,
                            progress_hook=progress_hook, is_cancelled=is_cancelled,
                        )
                except ImportError:
                    pass
                _validate_public_url(candidate)
                return _download_url(
                    session, candidate, folder, max_bytes=max_bytes,
                    max_duration_seconds=max_duration_seconds,
                    progress_hook=progress_hook, is_cancelled=is_cancelled,
                    referer=final_url,
                )
            except Exception as exc:
                last_error = exc
        if depth < 2:
            for follow in follows:
                try:
                    _validate_public_url(follow)
                except ValueError:
                    continue
                if follow not in visited and len(queue) < 30:
                    queue.append((follow, depth + 1))
    if last_error:
        raise ValueError(f"No se pudo resolver el enlace público: {last_error}") from last_error
    raise ValueError("La página no expone un video o archivo público descargable.")


def download_special_site(url: str, output_dir: str | Path, *,
                          max_bytes: int | None,
                          max_duration_seconds: int = 24 * 60 * 60,
                          progress_hook=None, is_cancelled=None) -> tuple[Path, str, int]:
    folder = Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    if is_mediafire_url(url):
        return _download_mediafire(
            url, folder, max_bytes=max_bytes,
            max_duration_seconds=max_duration_seconds,
            progress_hook=progress_hook, is_cancelled=is_cancelled,
        )
    if is_terabox_url(url):
        return _download_terabox(
            url, folder, max_bytes=max_bytes,
            max_duration_seconds=max_duration_seconds,
            progress_hook=progress_hook, is_cancelled=is_cancelled,
        )
    raise ValueError("Ese sitio no tiene un adaptador especial disponible.")
