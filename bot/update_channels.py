"""
Kanal takip botu.

Her çalıştığında channels.json içindeki tüm kanalları kontrol eder:
  1. Kanalın "page" alanı varsa resmi canlı yayın sayfasından güncel yayın adresini okur.
  2. Yeni adresi ve mevcut adresi test eder, çalışanı listeye yazar.
  3. Sonuçları STATUS.md dosyasına yazar.

Bot hiçbir kanalı listeden silmez. GitHub sunucuları yurt dışında olduğu için bazı
kanallar yurt dışından erişimi engelleyebilir; bu durumda mevcut adres korunur.
Kullanım: python bot/update_channels.py channels.json STATUS.md
"""
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130 Safari/537.36")
DEFAULT_PATTERN = r"""https?:(?:\\?/){2}[^"'\s<>]+?\.m3u8[^"'\s<>]*"""


def fetch(url, headers=None, limit=None):
    h = {"User-Agent": UA}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=15) as r:
        data = r.read(limit) if limit else r.read()
        return r.status, data.decode("utf-8", "ignore")


def resolve(ch):
    """Resmi sayfadan güncel adresi okur. Bulamazsa None döner."""
    page = ch.get("page")
    if not page:
        return None
    try:
        _, html = fetch(page)
    except Exception as e:
        print(f"  sayfa okunamadı: {e}")
        return None
    m = re.search(ch.get("pattern") or DEFAULT_PATTERN, html)
    if not m:
        return None
    url = m.group(1) if m.groups() and m.group(1) else m.group(0)
    return url.replace("\\/", "/").replace("&amp;", "&").replace("\\u0026", "&")


IPTV_ORG = "https://raw.githubusercontent.com/iptv-org/iptv/master/streams/tr.m3u"
# Yalnızca kanalların kendi sunucuları ve bilinen Türk yayın altyapıları.
# iptv-org'daki korsan/yeniden yayın sitelerinden gelen adresler asla kullanılmaz.
TRUSTED = re.compile(r"^https://([\w.-]+\.)?(trt\.com\.tr|daioncdn\.net|ercdn\.net|duhnet\.tv|"
                     r"powerapp\.com\.tr|mediatriple\.net|tgrthaber\.com|radyotvonline\.net)/")


def load_iptv_org():
    """iptv-org Türkiye listesini okur: {tvg-id: [adres, ...]} (yalnızca güvenilir sunucular)."""
    out = {}
    try:
        _, text = fetch(IPTV_ORG)
    except Exception as e:
        print(f"iptv-org okunamadı: {e}")
        return out
    tid = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF"):
            m = re.search(r'tvg-id="([^"@]*)', line)
            tid = m.group(1) if m else None
        elif line and not line.startswith("#"):
            if tid and TRUSTED.match(line):
                out.setdefault(tid, []).append(line)
            tid = None
    return out


def works(url, headers):
    """Yayın listesi (#EXTM3U) ya da radyolar için doğrudan ses akışı dönüyorsa çalışıyor sayılır."""
    if not url:
        return False
    h = {"User-Agent": UA, "Range": "bytes=0-2047"}
    h.update(headers or {})
    try:
        req = urllib.request.Request(url, headers=h)
        with urllib.request.urlopen(req, timeout=15) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            body = r.read(64).decode("utf-8", "ignore")
            if r.status not in (200, 206):
                return False
            return body.lstrip().startswith("#EXTM3U") or ctype.startswith("audio/")
    except Exception:
        return False


def youtube_is_live(video_id):
    try:
        _, page = fetch(f"https://www.youtube.com/watch?v={video_id}")
        # "isLive":true, bitmiş ya da başlamamış yayın sayfasında da geçer; o an
        # yayında olup olmadığını "isLiveNow" söyler.
        return '"isLiveNow":true' in page
    except Exception:
        return None  # bilinmiyor


def update_youtube(ch):
    """Kanalın resmi YouTube canlı yayını bittiyse o anki canlı yayına geçer.
    Yayın hâlâ canlıysa dokunmaz; böylece kanalın geçici özel yayınlarına atlamaz.
    Değişiklik yaptıysa True döner."""
    current = ch.get("youtube")
    if current and youtube_is_live(current) is not False:
        return False
    try:
        _, html = fetch(f"https://www.youtube.com/channel/{ch['youtubeChannel']}/live")
    except Exception as e:
        print(f"  YouTube kontrol edilemedi: {e}")
        return False
    m = re.search(r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([\w-]{11})"', html)
    if not m:
        # Kanalda o an canlı yayın yok ya da YouTube bot denetimi sayfası döndü.
        print(f"  YouTube yedeği {current or '-'} canlı değil, kanalda yeni canlı yayın bulunamadı")
        return False
    if m.group(1) != current:
        print(f"  YouTube canlı yayını değişti: {m.group(1)}")
        ch["youtube"] = m.group(1)
        return True
    return False


def update_youtube_uploads(ch, min_seconds=600, look=10):
    """7/24 canlı yayını olmayan kanal (ör. TV8): resmi YouTube kanalına yüklenen en yeni
    uzun videoyu (bölüm) yedek yapar. Gömülmeye izin vermeyen ve kısa videolar atlanır.
    Değişiklik yaptıysa True döner."""
    try:
        _, feed = fetch(f"https://www.youtube.com/feeds/videos.xml?channel_id={ch['youtubeChannel']}")
    except Exception as e:
        print(f"  YouTube akışı okunamadı: {e}")
        return False
    for vid in re.findall(r"<yt:videoId>([\w-]{11})</yt:videoId>", feed)[:look]:
        try:
            _, page = fetch(f"https://www.youtube.com/watch?v={vid}")
        except Exception:
            continue
        m = re.search(r'"lengthSeconds":"(\d+)"', page)
        if (not m or int(m.group(1)) < min_seconds or '"playableInEmbed":true' not in page
                or '"status":"OK"' not in page or '"isLive":true' in page or '"isUpcoming":true' in page):
            continue
        if vid != ch.get("youtube"):
            print(f"  YouTube yedeği: en yeni bölüm {vid} ({int(m.group(1)) // 60} dk)")
            ch["youtube"] = vid
            return True
        return False
    return False


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "channels.json"
    status_path = sys.argv[2] if len(sys.argv) > 2 else "STATUS.md"
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    rows, changed = [], False
    iptv = load_iptv_org()
    for ch in data["channels"]:
        name, headers, old = ch["name"], ch.get("headers", {}), ch.get("url", "")
        print(f"- {name}")
        if ch.get("youtubeChannel") and (
                update_youtube_uploads(ch) if ch.get("youtubeUploads") else update_youtube(ch)):
            changed = True
        if not ch.get("url") and not ch.get("page"):
            # Yalnızca resmi YouTube canlı yayını olan kanal
            live = youtube_is_live(ch.get("youtube", "")) if ch.get("youtube") else False
            rows.append((name, live is not False, "resmi YouTube canlı yayını"))
            continue
        if ch.get("resolveOnPlay"):
            # Adresi kısa süreli; uygulama her açılışta kendisi çözer. Burada yalnızca kontrol et.
            ok = works(resolve(ch), headers)
            rows.append((name, ok, "uygulama her açılışta güncel adresi okuyor"))
            continue

        new = resolve(ch)
        if new and new != old and works(new, headers):
            ch["url"] = new
            changed = True
            rows.append((name, True, "adres güncellendi"))
        elif works(old, headers):
            rows.append((name, True, ""))
        elif new and works(new, headers):
            ch["url"] = new
            changed = True
            rows.append((name, True, "adres güncellendi"))
        else:
            # Son çare: iptv-org'daki resmi adresi dene
            alt = next((u for u in iptv.get(ch.get("iptv", ""), []) if u != old and works(u, headers)), None)
            if alt:
                ch["url"] = alt
                changed = True
                rows.append((name, True, "adres iptv-org'dan güncellendi"))
            else:
                rows.append((name, False, "yurt dışından erişilemedi ya da yayın kapalı"))

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if changed:
        data["version"] = int(data.get("version", 1)) + 1
        data["updated"] = now
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")

    ok_count = sum(1 for _, ok, _ in rows if ok)
    lines = [
        "# Kanal durumu",
        "",
        f"Son kontrol: {now} · {ok_count}/{len(rows)} kanal erişilebilir",
        "",
        "Kontrol GitHub'ın yurt dışındaki sunucularından yapılır. Burada kapalı görünen",
        "bir kanal Türkiye'den açılıyor olabilir.",
        "",
        "| Kanal | Durum | Not |",
        "|---|---|---|",
    ]
    lines += [f"| {n} | {'✅' if ok else '⚠️'} | {note} |" for n, ok, note in rows]
    with open(status_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print(f"{ok_count}/{len(rows)} erişilebilir, değişiklik: {changed}")


if __name__ == "__main__":
    main()
