#!/usr/bin/env python3
"""Mirror the m kirk Substack onto mkirkwrites.com.

Substack blocks automatic visitors, so each essay comes from the email Substack
sends to subscribers. A daily scheduled task saves that email and runs this. It writes:
  essays/posts.json          every essay so far
  essays/<slug>/index.html   one page per essay
  essays/index.html          the full list
  index.html                 the three newest and the nav link, between the ESSAYS markers
  sitemap.xml                between the ESSAYS markers

Run from the repo root:
  python3 scripts/mirror-substack.py --email saved.html   add or update one essay
  python3 scripts/mirror-substack.py feed.xml             use a saved feed

The email file is the message's HTML body. If only the essay's own HTML was
saved, add --title, --date YYYY-MM-DD and, if there is one, --subtitle.
The first picture in an essay becomes its thumbnail. To add artwork yourself, use
--image /assets/essays/name.jpg --alt "What it shows": it goes at the top of the
essay and is used for the thumbnail and the link preview.
If anything is missing it stops with an error and changes nothing. An essay
edited or deleted on Substack has to be changed here by hand: Substack does not
email edits.
"""
import argparse
import base64
import datetime
import html
import json
import os
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup, Comment

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = "https://mkirkwrites.com"
SUBSTACK = "https://mkirkwrites.substack.com"
INTRO = "On war, evidence, and the people who have to decide before they know."

# Anything not listed here is unwrapped or dropped, so feed content can never
# add scripts, styles, forms or event handlers to the site.
KEEP = {"p", "h2", "h3", "ul", "ol", "li", "blockquote", "em", "strong", "a",
        "img", "figure", "figcaption", "hr", "br", "sup", "sub"}
ATTRS = {"a": {"href"}, "img": {"src", "alt", "width", "height"}}


def esc(s):
    return html.escape(s or "", quote=True)


def dashes(s):
    """House style: spaced en dashes, never em dashes."""
    return re.sub(r"\s*\u2014\s*", " \u2013 ", s or "")


def nice(p):
    d = datetime.date.fromisoformat(p["date"])
    return f"{d.day} {d.strftime('%B %Y')}"


def safe_url(u):
    return urlparse(u or "").scheme in ("https", "http", "mailto") or (u or "").startswith("#")


def picture(u):
    return bool(u) and (urlparse(u).scheme == "https" or u.startswith("/assets/"))


def clean(raw):
    s = BeautifulSoup(raw, "html.parser")
    for c in s.find_all(string=lambda t: isinstance(t, Comment)):
        c.extract()
    for el in s.select("script, style, svg, form, button, input, iframe, object, embed, "
                       ".button-wrapper, .subscription-widget-wrap, .subscription-widget-wrap-editor, "
                       ".image-link-expand"):
        el.decompose()
    for old, new in (("h1", "h2"), ("h4", "h3"), ("h5", "h3"), ("h6", "h3"), ("b", "strong"), ("i", "em")):
        for el in s.find_all(old):
            el.name = new
    for el in s.find_all(True):
        if el.name not in KEEP:
            el.unwrap()
            continue
        for a in list(el.attrs):
            if el.name == "figure" and a == "class" and "es-right" in el["class"]:
                el["class"] = "es-right"
            elif a not in ATTRS.get(el.name, ()):
                del el[a]
        if el.name == "a" and not safe_url(el.get("href")):
            el.unwrap()
        elif el.name == "img":
            if not picture(el.get("src")):
                el.decompose()
            else:
                el["alt"] = el.get("alt", "")
                el["loading"] = "lazy"
    for el in s.find_all(["p", "figure", "a"]):
        if not el.get_text(strip=True) and not el.find("img"):
            el.decompose()
    return dashes(str(s)).strip()


def plain_link(u):
    """Emails wrap links in redirects that carry the reader's own token. Undo that."""
    m = re.match(r"https://substack\.com/redirect/2/([\w-]+)", u or "")
    if m:
        part = m[1] + "=" * (-len(m[1]) % 4)
        try:
            return json.loads(base64.urlsafe_b64decode(part))["e"]
        except (ValueError, KeyError):
            return "https://substack.com"
    if re.match(r"https://substack\.com/redirect/", u or ""):
        return u.split("?")[0]
    return u


def read_email(path, title, subtitle, date, image=None, alt=None):
    s = BeautifulSoup(open(path, encoding="utf-8").read(), "html.parser")
    body = s.select_one("div.body.markup")
    if body:
        head, sub, when = s.select_one(".post-title"), s.select_one("h3.subtitle, .subtitle"), s.select_one("time[datetime]")
        title = title or (head.get_text(" ", strip=True) if head else "")
        subtitle = subtitle or (sub.get_text(" ", strip=True) if sub else "")
        if not date and when:
            t = datetime.datetime.fromisoformat(when["datetime"].replace("Z", "+00:00"))
            date = t.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    else:
        body = s
    if not (title and date):
        raise SystemExit("Title or date missing. Nothing changed.")
    datetime.date.fromisoformat(date)
    for a in body.find_all("a"):
        if a.get("href"):
            a["href"] = plain_link(a["href"])
    text = clean(str(body))
    words = len(BeautifulSoup(text, "html.parser").get_text(" ").split())
    if words < 50:
        raise SystemExit(f"Only {words} words found, so this is not a whole essay. Nothing changed.")
    title = dashes(title).strip()
    slug = re.sub(r"[^a-z0-9]+", "-", re.sub(r"[\u2018\u2019']", "", title.lower())).strip("-")
    if image and not (picture(image) and alt):
        raise SystemExit("--image needs an https or /assets/ address, and --alt. Nothing changed.")
    print(f"{title!r}, {date}, {words} words, /essays/{slug}/")
    return [{"slug": slug, "title": title, "subtitle": dashes(subtitle or "").strip(),
             "date": date, "url": f"{SUBSTACK}/p/{slug}", "html": text,
             **({"image": image, "alt": alt} if image else {})}]


def thumb(p):
    """The essay's own artwork, or else its first picture."""
    if p.get("image"):
        return p["image"]
    img = BeautifulSoup(p["html"], "html.parser").find("img")
    return img["src"] if img else None


def read_feed(src):
    data = open(src, "rb").read()
    channel = ET.fromstring(data).find("channel")
    if channel is None:
        raise SystemExit("This is not a Substack feed. Nothing changed.")
    out = []
    for it in channel.findall("item"):
        link = it.findtext("link") or ""
        slug = link.rstrip("/").split("/p/")[-1].split("?")[0]
        if "/p/" not in link or not re.fullmatch(r"[a-z0-9-]+", slug):
            continue
        body = clean(it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or "")
        if not body:
            continue
        out.append({"slug": slug, "title": dashes(it.findtext("title")).strip(),
                    "subtitle": dashes(it.findtext("description")).strip(),
                    "date": parsedate_to_datetime(it.findtext("pubDate")).date().isoformat(),
                    "url": f"{SUBSTACK}/p/{slug}", "html": body})
    return out


CSS = """
.es{background:var(--parch);color:var(--ink);padding:64px 24px 88px}
.es-in{max-width:680px;margin:0 auto}
.es h1{font-family:'Fraunces',Georgia,serif;font-weight:300;font-size:clamp(36px,6vw,56px);line-height:1.1;text-wrap:balance}
.es-sub{font-size:21px;line-height:1.5;margin-top:14px}
.es-date{color:#5F4C40;font-size:16px;margin-top:12px}
.es a{color:#8A3A20}
.es-body{font-size:19px;line-height:1.7;margin-top:36px;overflow-wrap:anywhere}
.es-body>*+*{margin-top:1.15em}
.es-body h2,.es-body h3{font-family:'Fraunces',Georgia,serif;font-weight:400;line-height:1.25;margin-top:1.8em}
.es-body ul,.es-body ol{padding-left:1.4em}
.es-body blockquote{padding-left:1.2em;border-left:1px solid var(--taupe);font-style:italic}
.es-body figcaption{font-size:16px;color:#5F4C40;margin-top:8px}
.es-body img{height:auto}
.es-more{margin-top:52px;padding-top:26px;border-top:1px solid rgba(20,24,28,.25);display:flex;flex-wrap:wrap;gap:6px 28px}
.es-more a,.es-top a{display:inline-block;padding:10px 0}
.es-list{list-style:none;margin-top:44px}
.es-art{display:block;width:100%;height:auto;margin-top:32px}
.es-body figure.es-right{float:right;width:44%;margin:6px 0 18px 28px}
.es-body figure img{display:block;width:100%}
@media(max-width:560px){.es-body figure.es-right{float:none;width:auto;margin:1.15em 0 0}}
.es-list li{display:flex;flex-wrap:wrap;gap:16px 26px;align-items:flex-start;padding:26px 0;border-top:1px solid rgba(20,24,28,.25)}
.es-list li>div{flex:999 1 280px;min-width:0}
.es-thumb{flex:0 1 210px}
.es-thumb img{display:block;width:100%;aspect-ratio:1200/630;object-fit:cover}
.es-list h2{font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:30px;line-height:1.2}
.es-list h2 a{color:var(--ink);text-decoration:none}
.es-list h2 a:hover{text-decoration:underline}
@media(max-width:480px){.site-nav .nav-inner{padding:12px 24px}.site-nav .nav-links{gap:20px}}
.es a:focus-visible{outline:3px solid var(--denim);outline-offset:3px}
"""


def shell(title, desc, path, main, kind="website", image=None):
    image = image or "/assets/og/og_default.jpg"
    image = SITE + image if image.startswith("/") else image
    url = f"{SITE}{path}"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<!-- Built by scripts/mirror-substack.py. Edit the essay on Substack, not here. -->
<title>{esc(title)}</title>
<meta name="description" content="{esc(desc)}">
<link rel="canonical" href="{url}">
<meta property="og:type" content="{kind}">
<meta property="og:site_name" content="m kirk">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(desc)}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{esc(image)}">
<meta name="twitter:card" content="summary_large_image">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@0,700;1,400&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,700;1,8..60,400&family=Fraunces:ital,opsz,wght@0,9..144,300..400;1,9..144,300&display=swap" rel="stylesheet">
<link rel="stylesheet" href="/mkirk-style.css">
<style>{CSS}</style>
<meta name="tdm-reservation" content="1">
<meta name="tdm-policy" content="{SITE}/terms.html">
<meta name="robots" content="noai, noimageai">
<link rel="icon" href="/favicon.ico" sizes="32x32">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
</head>
<body>
<nav class="site-nav"><div class="nav-inner">
  <a href="/" class="logo">m kirk</a>
  <ul class="nav-links">
    <li><a href="/books.html">Books</a></li>
    <li><a href="/essays/">Essays</a></li>
    <li><a href="/mkirk-about.html">About</a></li>
    <li><a href="/contact.html">Contact</a></li>
  </ul>
</div></nav>
<main class="es"><div class="es-in">
{main}
</div></main>
<footer class="site-footer"><div class="footer-inner">
  <a href="/" class="logo" style="font-size:32.5px;">m kirk</a>
  <span class="footer-social" style="flex-wrap:wrap;gap:4px 20px;"><a href="https://instagram.com/mkirkwrites" target="_blank" rel="noopener" style="color:inherit;text-decoration:none;">Instagram</a><a href="https://facebook.com/1266104096596961" target="_blank" rel="noopener" style="color:inherit;text-decoration:none;">Facebook</a><a href="https://tiktok.com/@mkirkwrites" target="_blank" rel="noopener" style="color:inherit;text-decoration:none;">TikTok</a></span>
  <a href="/terms.html" class="footer-social">Terms &amp; rights</a>
  <a href="/privacy.html" class="footer-social">Privacy</a>
  <span class="footer-copy">© m kirk · All rights reserved</span>
</div></footer>
<script src="/mkirk-analytics.js?v=1" defer></script>
</body>
</html>
"""


def essay_page(p):
    main = f"""<p class="es-top"><a href="/essays/">All essays</a></p>
<article>
<h1>{esc(p['title'])}</h1>
{f'<p class="es-sub">{esc(p["subtitle"])}</p>' if p['subtitle'] else ''}
<p class="es-date"><time datetime="{p['date']}">{nice(p)}</time></p>
{f'<img class="es-art" src="{esc(p["image"])}" alt="{esc(p["alt"])}">' if p.get("image") else ''}
<div class="es-body">
{p['html']}
</div>
</article>
<div class="es-more"><a href="{SUBSTACK}/subscribe">Get the next essay by email</a><a href="{esc(p['url'])}">Comment on Substack</a></div>"""
    return shell(f"{p['title']} – m kirk", p["subtitle"] or INTRO, f"/essays/{p['slug']}/", main, "article", thumb(p))


def items(posts, tag):
    return "\n".join(
        '<li>' + (f'<a class="es-thumb" href="/essays/{p["slug"]}/" tabindex="-1" aria-hidden="true"><img src="{esc(thumb(p))}" alt="" loading="lazy"></a>' if thumb(p) else "")
        + f'<div><{tag}><a href="/essays/{p["slug"]}/">{esc(p["title"])}</a></{tag}>'
        + (f'<p>{esc(p["subtitle"])}</p>' if p["subtitle"] else "")
        + f'<p class="es-date"><time datetime="{p["date"]}">{nice(p)}</time></p></div></li>' for p in posts)


def write(path, text):
    full = os.path.join(ROOT, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    if not os.path.exists(full) or open(full, encoding="utf-8").read() != text:
        open(full, "w", encoding="utf-8").write(text)
        print("wrote", path)


def between(path, block, mark="ESSAYS"):
    """Replace what sits between the ESSAYS markers in a page that has them."""
    text = open(os.path.join(ROOT, path), encoding="utf-8").read()
    new, n = re.subn(rf"(<!-- {mark}:START[^>]*-->).*?(<!-- {mark}:END -->)",
                     lambda m: f"{m[1]}\n{block}\n{m[2]}", text, flags=re.S)
    if n:
        write(path, new)
    else:
        raise SystemExit(f"No {mark} markers in {path}.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("feed", nargs="?")
    for o in ("--email", "--title", "--subtitle", "--date", "--image", "--alt"):
        ap.add_argument(o)
    a = ap.parse_args()
    if not (a.email or a.feed):
        ap.error("give --email FILE or a saved feed")
    fresh = read_email(a.email, a.title, a.subtitle, a.date, a.image, a.alt) if a.email else read_feed(a.feed)
    store = os.path.join(ROOT, "essays", "posts.json")
    posts = {p["slug"]: p for p in (json.load(open(store, encoding="utf-8")) if os.path.exists(store) else [])}
    for p in fresh:  # keep artwork that was added here when an essay is read again
        old = posts.get(p["slug"], {})
        posts[p["slug"]] = {**{k: old[k] for k in ("image", "alt") if k in old}, **p}
    if not posts:
        print("No essays published yet. Nothing changed.")
        return
    posts = sorted(posts.values(), key=lambda p: (p["date"], p["slug"]), reverse=True)
    write("essays/posts.json", json.dumps(posts, ensure_ascii=False, indent=1) + "\n")
    for p in posts:
        write(f"essays/{p['slug']}/index.html", essay_page(p))
    write("essays/index.html", shell("Essays – m kirk", INTRO, "/essays/", f"""<h1>Essays</h1>
<p class="es-sub">{INTRO}</p>
<p class="es-top"><a href="{SUBSTACK}/subscribe">Get them by email</a></p>
<ul class="es-list">
{items(posts, 'h2')}
</ul>"""))
    serif = "font-family:Fraunces,Georgia,serif"
    rows = "\n".join(
        f'<article style="padding:{"0 0 26px" if i == 0 else "26px 0"};{"" if i == 0 else "border-top:1px solid rgba(20,24,28,.25)"};display:flex;flex-wrap:wrap;gap:16px 26px;align-items:flex-start">'
        + (f'<a href="/essays/{p["slug"]}/" tabindex="-1" aria-hidden="true" style="flex:0 1 230px"><img src="{esc(thumb(p))}" alt="" loading="lazy" style="display:block;width:100%;aspect-ratio:1200/630;object-fit:cover"></a>' if thumb(p) else "")
        + '<div style="flex:999 1 280px;min-width:0">'
        f'<h3 style="margin:0;{serif};font-weight:400;font-size:30px;line-height:1.2">'
        f'<a href="/essays/{p["slug"]}/" style="color:#14181C;text-decoration:none">{esc(p["title"])}</a></h3>'
        + (f'<p style="margin:8px 0 0">{esc(p["subtitle"])}</p>' if p["subtitle"] else "")
        + f'<p style="margin:6px 0 0;color:#5F4C40;font-size:16px"><time datetime="{p["date"]}">{nice(p)}</time></p></div></article>'
        for i, p in enumerate(posts[:3]))
    link = 'style="color:#8A3A20;padding:10px 0"'
    between("index.html", f"""<section id="essays" aria-labelledby="essays-title" style="background:#EAE0D0;color:#14181C;padding:clamp(52px,6vw,80px) 0">
<div style="max-width:1200px;margin:0 auto;padding:0 24px;display:flex;flex-wrap:wrap;gap:36px 88px">
<div style="flex:1 1 280px;display:flex;flex-direction:column;gap:16px">
<h2 id="essays-title" style="margin:0;{serif};font-weight:300;font-size:clamp(34px,4vw,54px);line-height:1.1">Essays</h2>
<p style="margin:0;font-size:20px;line-height:1.5">{INTRO}</p>
<div style="display:flex;flex-wrap:wrap;gap:0 24px"><a href="/essays/" {link}>All essays</a><a href="{SUBSTACK}/subscribe" {link}>Subscribe on Substack</a></div>
</div>
<div style="flex:999 1 440px;min-width:0">
{rows}
</div>
</div>
</section>""")
    between("index.html", '<a href="/essays/" style="color:#D4704A;text-decoration:none;padding:10px 0">Essays</a>', "ESSAYS-NAV")
    between("sitemap.xml", "\n".join(
        f"  <url><loc>{SITE}{u}</loc><lastmod>{d}</lastmod></url>"
        for u, d in [("/essays/", posts[0]["date"])] + [(f"/essays/{p['slug']}/", p["date"]) for p in posts]))


if __name__ == "__main__":
    main()
