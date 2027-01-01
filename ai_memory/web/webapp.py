"""Admin web for ai-memory (Starlette, localhost only).

Login = master passphrase (verify_master). Session via a signed cookie.
Provides: agent/key management, a permission matrix, a memory browser (content is
decrypted ONLY here in the browser, never on disk) and history.

Language: source strings are English, Czech comes from i18n.py (switcher in the header).

Served by ai_memory/server/app.py (`ai-memory run`) at /, next to MCP at /mcp.
Passphrase: env AI_MEMORY_PASSPHRASE / systemd-ask-password / prompt.
"""
from __future__ import annotations

import base64
from contextvars import ContextVar
from functools import lru_cache, partial
import html
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, quote_plus, urlsplit

import uvicorn
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import HTTPConnection, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import (FileResponse, HTMLResponse, JSONResponse,
                                 RedirectResponse, Response)
from starlette.routing import Route

from ai_memory.features import backup
from ai_memory.core.version import __version__
# cli, for the autostart switches. Safe despite cli importing this module back: that
# import happens inside _serve(), not at module level.
from ai_memory import cli
from ai_memory.features import export
from ai_memory.features import restore
from ai_memory.features import instructions as ai_instructions
from ai_memory.core import keystore
from ai_memory.features import clock
from ai_memory.features import links
from ai_memory.features import lint
from ai_memory.features import namespaces
from ai_memory.features import reminders
from ai_memory.features import timeline
from ai_memory.features.sections import FULL_READ_LIMIT
from ai_memory.features import updates
from ai_memory.features import upkeep
from ai_memory.features import usage
from ai_memory.server import netconf, transfer
from ai_memory.web.i18n import DEFAULT_LANG, LANGS, get_lang, set_lang, t
from ai_memory.core import paths
from ai_memory.core.store import PERMS, SecureStore, _safe, lf, slugify
from ai_memory.core.unlock import get_passphrase

DB = str(paths.db_path())
STORE: SecureStore | None = None

CSS = """
/* Ailurus Memory. One inline sheet, no web fonts, no CDN: the admin web must work
   offline and under a strict CSP.
   Neutral greys carry the page. Colour means something: orange (the logo's) marks where
   you are and what is focused, green / yellow / red are success / warning / error. */
/*PALETTE*/
*{box-sizing:border-box}
body{margin:0;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
     color:var(--fg);background:var(--bg)}
a{color:var(--link);text-decoration:none}
a:hover{text-decoration:underline}
header{position:sticky;top:0;z-index:5;background:var(--surface);
       border-bottom:1px solid var(--border)}
header .in{max-width:1100px;margin:0 auto;padding:.55rem 1.2rem;display:flex;
           align-items:center;gap:1.2rem;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:.6rem;font-weight:700;letter-spacing:-.01em;
       white-space:nowrap}
.brand svg{width:34px;height:auto;flex:none;display:block}
.brand .ver{font-weight:600;font-size:.72rem;color:var(--muted);background:var(--surface2);
            border-radius:999px;padding:.08rem .5rem}
nav{display:flex;gap:.2rem;flex:1;flex-wrap:wrap}
nav a{color:var(--muted);padding:.38rem .75rem;border-radius:8px;font-weight:500}
nav a:hover{background:var(--surface2);color:var(--fg);text-decoration:none}
nav a.here{background:var(--surface2);color:var(--fg);box-shadow:inset 0 -2px 0 var(--accent)}
/* longer words than English and Czech: a little more room keeps the menu on one line */
:root:not(:lang(en),:lang(cs)) header .in{max-width:1200px}
:root:not(:lang(en),:lang(cs)) nav a{padding:.38rem .5rem}
.subnav{display:flex;gap:.2rem;flex-wrap:wrap;margin:0 0 1.2rem;border-bottom:1px solid var(--border)}
.subnav a{color:var(--muted);padding:.4rem .8rem;font-weight:500;border-bottom:2px solid transparent;
          margin-bottom:-1px}
.subnav a:hover{color:var(--fg);text-decoration:none}
.subnav a.here{color:var(--fg);border-bottom-color:var(--accent)}
.jump{display:flex;gap:.4rem 1rem;flex-wrap:wrap;margin:0 0 1.2rem}
h2.group{font-size:1.1rem;margin:2rem 0 .7rem;scroll-margin-top:5rem}
section.card h3[id]{scroll-margin-top:5rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:1rem;margin:0 0 1.5rem}
.tile{display:block;background:var(--surface);border:1px solid var(--border);
      border-radius:var(--radius);padding:.9rem 1.1rem;color:var(--fg);box-shadow:var(--shadow)}
a.tile:hover{border-color:var(--muted);text-decoration:none}
.tile b{display:block;font-size:1.45rem;letter-spacing:-.02em;overflow-wrap:anywhere}
.tile span{color:var(--muted);font-size:.88rem}
.switches{display:flex;gap:.35rem;align-items:center}
.switches select{border-color:var(--border);font-size:.85rem;padding:.25rem .4rem;margin:0}
table.matrix th{text-transform:none;letter-spacing:0;font-size:.85rem;white-space:nowrap}
table.matrix td{white-space:nowrap}
.tools{display:flex;gap:.5rem;align-items:center;color:var(--muted);font-size:.88rem}
main{max-width:1100px;margin:0 auto;padding:1.4rem 1.2rem 4rem}
/* the memory list: name, description, tags, updated -- wide so the description shows */
main.wide{max-width:1500px}
/* only the table or the graph is wider: what stands above it keeps its place, or the menu
   would jump sideways between the pages of one section */
main.wide>.subnav,main.wide>h2,main.wide>p{max-width:calc(1100px - 2.4rem);margin-left:auto;margin-right:auto}
/* a short page has no scrollbar and a long one has; keep the room for it on both */
html{scrollbar-gutter:stable}
h1{font-size:1.5rem;letter-spacing:-.02em}
h2{font-size:1.35rem;margin:.3rem 0 1rem;letter-spacing:-.02em}
h3{font-size:1.02rem;margin:0 0 .7rem}
.card,section.card,fieldset.card{background:var(--surface);border:1px solid var(--border);
      border-radius:var(--radius);padding:1.1rem 1.2rem;margin:0 0 1rem;box-shadow:var(--shadow)}
.signin{max-width:380px;margin:9vh auto;text-align:center;background:var(--surface);
        border:1px solid var(--border);border-radius:var(--radius);padding:2rem 1.8rem;
        box-shadow:var(--shadow)}
.signin svg{width:110px;height:auto;display:block;margin:0 auto .6rem}
.signin h1{font-size:1.35rem;margin:.2rem 0 .2rem}
.signin form{text-align:left;margin-top:1.2rem}
.signin input{width:100%}
.signin button{width:100%;margin:1rem 0 0}
table{border-collapse:separate;border-spacing:0;width:100%;margin:.6rem 0 1rem;
      background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);
      overflow:hidden}
.card table{border:none;border-radius:0;background:transparent}
th{font-size:.74rem;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);
   font-weight:600;text-align:left;padding:.55rem .7rem;border-bottom:1px solid var(--border);
   background:var(--surface2)}
td{padding:.55rem .7rem;border-bottom:1px solid var(--border);text-align:left;
   vertical-align:top;font-size:.94rem}
tr:last-child>td{border-bottom:none}
tbody tr:hover>td{background:var(--surface2)}
code{font:.85rem ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--surface2);
     padding:.08rem .35rem;border-radius:5px;word-break:break-all}
input,select{font:inherit;color:var(--fg);background:var(--surface);
             border:1px solid var(--field);border-radius:9px;padding:.45rem .65rem;margin:.15rem 0;
             max-width:100%}
input:focus,select:focus,textarea:focus{outline:none;border-color:var(--accent);
             box-shadow:0 0 0 3px var(--accent-soft)}
input[type=checkbox],input[type=radio]{accent-color:var(--accent)}
section.card input:not([type=checkbox]):not([type=radio]):not([type=file]):not([type=number]){width:min(30rem,100%)}
input[type=number]{width:7rem}
label{font-size:.92rem}
.row{display:flex;gap:.9rem;flex-wrap:wrap;align-items:end}
.row>div{flex:1;min-width:200px}
section.card .row>div input{width:100%}
.row label,section.card form>label:not(.switch){display:block;font-weight:600;margin:.7rem 0 .2rem}
label.switch{display:flex;gap:.5rem;align-items:center;margin:.8rem 0 .2rem;font-weight:500}
button{font:inherit;font-size:.9rem;font-weight:600;padding:.48rem .95rem;cursor:pointer;
       background:var(--surface);color:var(--fg);border:1px solid var(--field);
       border-radius:9px;margin:.15rem .2rem .15rem 0}
button:hover{border-color:var(--muted)}
/* the main button of a form is filled; one that repeats in every table row, or sits beside
   the main one (form.inline), is not -- a page of filled buttons has no main button */
form:not(.inline) button:not([type=button]):not(.danger):not(.ghost):not(.linkbtn),button.primary{
       background:var(--btn);border-color:var(--btn);color:var(--btn-fg)}
form:not(.inline) button:not([type=button]):not(.danger):not(.ghost):not(.linkbtn):hover{opacity:.88}
button:focus-visible,a:focus-visible,summary:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
button.ghost{background:transparent;font-weight:500;color:var(--muted)}
button.linkbtn{background:none;border:none;padding:0;margin:0;color:var(--link);
               font-weight:500;font-size:inherit}
small{color:var(--muted)}
.key{background:var(--key-bg);border:1px solid var(--key-border);color:var(--key-fg);
     padding:.7rem;font-family:ui-monospace,monospace;word-break:break-all;border-radius:9px}
.danger{color:var(--danger)}
button.danger{color:var(--danger);border-color:color-mix(in srgb,var(--danger) 45%,var(--border))}
pre{white-space:pre-wrap;background:var(--surface2);border:1px solid var(--border);
    padding:.7rem;border-radius:9px;font-size:.85rem}
.muted{color:var(--muted);font-size:.9rem}
.banner{border:1px solid color-mix(in srgb,var(--accent) 40%,transparent);background:var(--warn-soft);
        padding:.7rem 1rem;border-radius:var(--radius);margin:0 0 1rem}
/* colour rule (David 2026-11-14): green = success, yellow = warning, red = error */
.warn{color:var(--warn)}
.stale{color:var(--warn)}
.filters{display:flex;gap:.8rem;align-items:center;flex-wrap:wrap;margin:0 0 1rem;
         background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);
         padding:.8rem 1rem;box-shadow:var(--shadow)}
.filters label{color:var(--muted);font-size:.88rem}
.inline{display:inline;margin-right:.2rem}
dialog{border:1px solid var(--border);border-radius:var(--radius);background:var(--surface);
  color:var(--fg);box-shadow:var(--shadow);padding:1.2rem 1.4rem;width:min(36rem,calc(100% - 2rem))}
dialog::backdrop{background:rgba(0,0,0,.5)}
dialog h3{margin-top:0}
dialog input:not([type=checkbox]):not([type=file]){width:100%}
dialog .actions{display:flex;gap:.5rem;justify-content:flex-end;margin-top:1rem;flex-wrap:wrap}
dialog .actions form{margin:0}
.inline input{width:9rem}
a.tag{display:inline-block;background:var(--surface2);color:var(--fg);
      border-radius:999px;padding:.06rem .6rem;margin:.1rem .2rem .1rem 0;
      font-size:.82rem;font-weight:500;text-decoration:none}
a.tag:hover{background:var(--accent-soft)}
tr:hover a.tag,tr.detail a.tag{background:var(--accent-soft)}
.ok{color:var(--ok)}
td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
th.sortable{cursor:pointer;user-select:none;white-space:nowrap}
th.sortable:hover{color:var(--fg)}
th[aria-sort=ascending]::after{content:" \\25b4"}
th[aria-sort=descending]::after{content:" \\25be"}
td.tags{min-width:7rem}
/* memory list: a long description is clamped to two lines (the whole text is in the
   row's expander) and long paths/URLs/names may break anywhere -- without that one
   unbreakable token sets the table's minimum width and it runs past the page */
td.desc{min-width:14rem;width:40%}
td.desc .clamp{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;
               line-clamp:2;overflow:hidden;overflow-wrap:anywhere}
td.name{overflow-wrap:anywhere;min-width:8rem}
td.date{white-space:nowrap}
.tablewrap{overflow-x:auto}
.tablewrap>table{margin:.6rem 0 1rem}
img.thumb{max-width:140px;max-height:100px;display:block;border:1px solid var(--border);
          border-radius:6px;background:var(--surface)}
button.expander{border:none;background:none;padding:0 .3rem;color:var(--muted);
                font-size:.9rem;line-height:1;margin:0}
tr.detail>td{background:var(--surface2)}
.detailbox p{margin:.3rem 0;overflow-wrap:anywhere}
.agentlist{display:flex;gap:1rem;flex-wrap:wrap}
.agentbox{white-space:nowrap}
legend{padding:0 .4rem;color:var(--muted);font-size:.9rem}
textarea.editor{width:100%;font-family:ui-monospace,monospace;font-size:.9rem;
                line-height:1.45;background:var(--surface);color:var(--fg);
                border:1px solid var(--border);border-radius:9px;padding:.7rem;
                resize:vertical;tab-size:2}
.memlayout{display:grid;grid-template-columns:230px minmax(0,1fr);gap:1rem;align-items:start}
.memmain{min-width:0}
.tagtree{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);
         padding:.8rem .9rem;box-shadow:var(--shadow);font-size:.9rem}
.tagtree h3{margin:0 0 .5rem;font-size:.92rem}
.tagtree ul{list-style:none;margin:0;padding:0}
.tagtree ul ul{margin:.1rem 0 .2rem .9rem;border-left:1px solid var(--border);padding-left:.45rem}
.treeitem{display:flex;justify-content:space-between;align-items:center;gap:.4rem;
          padding:.22rem .45rem;border-radius:6px;color:var(--fg);text-decoration:none;
          overflow-wrap:anywhere}
.treeitem:hover{background:var(--surface2);text-decoration:none}
.treeitem.here{background:var(--accent-soft);box-shadow:inset 2px 0 0 var(--accent);font-weight:600}
.treecnt{color:var(--muted);font-size:.78rem;font-variant-numeric:tabular-nums;flex:none}
.treebranch>summary{display:flex;align-items:center;gap:.2rem;cursor:pointer;list-style:none;
                    padding:.08rem 0}
.treebranch>summary::-webkit-details-marker{display:none}
.treebranch>summary::before{content:"\\25b8";color:var(--muted);font-size:.75rem;width:.85rem;
                            text-align:center;flex:none}
.treebranch[open]>summary::before{content:"\\25be"}
.treebranch>summary>.treeitem{flex:1;min-width:0}
.treeleaf>.treeitem{margin-left:1rem}
.edbar{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:.35rem;
       margin:.35rem 0 .4rem}
.edbar .edgroup{display:flex;flex-wrap:wrap;gap:.25rem;align-items:center}
.edbar button{margin:0;padding:.28rem .58rem;font-size:.82rem;border-radius:7px}
.edbar button.active{background:var(--accent-soft);border-color:var(--accent);color:var(--fg)}
.edwrap.mode-edit .mdpreview{display:none}
.edwrap.mode-preview .edpane{display:none}
.edwrap.mode-split{display:grid;grid-template-columns:1fr 1fr;gap:.8rem;align-items:stretch}
.edpane{position:relative;min-width:0}
.mdpreview{background:var(--surface);border:1px solid var(--border);border-radius:9px;
           padding:.8rem 1rem;min-height:22rem;max-height:70vh;overflow-y:auto;
           overflow-wrap:anywhere;font-size:.94rem;line-height:1.55}
.mdpreview h1,.mdpreview h2,.mdpreview h3,.mdpreview h4,.mdpreview h5,.mdpreview h6{
           margin:.9rem 0 .4rem;line-height:1.25}
.mdpreview h1:first-child,.mdpreview h2:first-child,.mdpreview h3:first-child{margin-top:0}
.mdpreview p{margin:.45rem 0}
.mdpreview ul,.mdpreview ol{margin:.4rem 0 .4rem 1.3rem;padding:0}
.mdpreview blockquote{margin:.5rem 0;padding:.2rem .8rem;border-left:3px solid var(--border);
                      color:var(--muted)}
.mdpreview pre{margin:.6rem 0;overflow-x:auto}
.mdpreview table{margin:.6rem 0;font-size:.88rem}
.mdpreview a.wikilink{background:var(--accent-soft);padding:.04rem .32rem;border-radius:5px;
                      color:var(--link);font-weight:500}
.mdpreview span.wikilink.broken{border-bottom:1px dashed var(--warn);color:var(--warn);
                                padding:.04rem .2rem}
.mdpreview hr{border:none;border-top:1px solid var(--border);margin:.9rem 0}
.acbox{position:absolute;left:0;right:0;z-index:10;background:var(--surface);
       border:1px solid var(--border);border-radius:9px;box-shadow:var(--shadow);
       max-height:240px;overflow-y:auto;margin-top:.2rem}
.acitem{display:flex;justify-content:space-between;gap:.6rem;padding:.4rem .65rem;
        cursor:pointer;font-size:.86rem;border-bottom:1px solid var(--border)}
.acitem:last-child{border-bottom:none}
.acitem.active,.acitem:hover{background:var(--accent-soft)}
.acitem .acname{font-weight:600;white-space:nowrap}
.acitem .acdesc{color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.acempty{padding:.45rem .65rem;color:var(--muted);font-size:.85rem}
.backlinks{list-style:none;padding:0;margin:0}
.backlinks li{padding:.22rem 0;overflow-wrap:anywhere}
#ver-dialog{width:min(48rem,calc(100% - 2rem))}
#ver-content{max-height:55vh;overflow:auto;margin:.6rem 0}
#ver-modes{flex-wrap:wrap}
#ver-modes .active{border-color:var(--link);color:var(--link)}
.dl{display:block;white-space:pre-wrap;padding:0 .4rem;min-height:1.3em}
.dl.add{background:color-mix(in srgb,var(--ok) 16%,transparent)}
.dl.del{background:color-mix(in srgb,var(--danger) 14%,transparent)}
.hitplace{margin:.35rem 0 0;padding-left:.7rem;border-left:3px solid var(--border)}
.cardhead{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:.5rem;margin:0 0 .5rem}
.cardhead h3{margin:0}
.cardhead-tools{display:flex;align-items:center;flex-wrap:wrap;gap:.35rem;font-size:.88rem}
.cardhead-tools button{margin:0;padding:.24rem .55rem;font-size:.82rem;border-radius:7px}
.lg-depth.active{background:var(--accent-soft);border-color:var(--accent);color:var(--fg)}
.graphbar{display:flex;gap:.55rem;align-items:center;flex-wrap:wrap;margin:0 0 .8rem;
          background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);
          padding:.65rem .9rem;box-shadow:var(--shadow)}
.graphbar button{margin:0;padding:.35rem .65rem;font-size:.88rem}
.graphbar input[type=search],.graphbar input[type=text]{min-width:160px}
.graphbar .gfocus{display:inline-flex;align-items:center;gap:.4rem;font-size:.88rem;
                  background:var(--accent-soft);padding:.2rem .55rem;border-radius:8px}
.graphbar .gspacer{flex:1}
.graphbox{position:relative;background:var(--bg);border:1px solid var(--border);
          border-radius:var(--radius);overflow:hidden;user-select:none}
.graphbox-full{height:calc(100vh - 250px);min-height:460px}
.graphbox-local{height:300px}
.graphbox canvas{display:block;width:100%;height:100%;cursor:grab}
.graphbox.dragging canvas{cursor:grabbing}
.graphlegend{display:flex;flex-wrap:wrap;gap:.2rem 1rem;margin:.6rem 0 0;font-size:.86rem;color:var(--muted)}
.graphlegend[hidden]{display:none}
.graphlegend i{display:inline-block;width:.65rem;height:.65rem;border-radius:50%;margin-right:.35rem}
.graphtip{position:absolute;pointer-events:none;z-index:12;max-width:290px;
          background:var(--surface);border:1px solid var(--border);border-radius:8px;
          padding:.45rem .65rem;box-shadow:var(--shadow);font-size:.82rem;line-height:1.35}
.graphtip-title{font-weight:700;word-break:break-word}
.graphtip-desc{color:var(--muted);margin-top:.15rem}
.graphtip-tags{color:var(--link);margin-top:.2rem;font-size:.76rem}
.graphempty{position:absolute;left:50%;bottom:1rem;transform:translateX(-50%);
            background:var(--surface);border:1px solid var(--border);border-radius:8px;
            padding:.35rem .75rem;color:var(--muted);font-size:.86rem;pointer-events:none}
@media (max-width:860px){.memlayout,.edwrap.mode-split{grid-template-columns:1fr}}
@media (max-width:640px){header .in{gap:.5rem}nav{order:3;width:100%}main{padding:1rem}}
"""


_LIGHT = """color-scheme:light;
  --bg:#f5f5f6; --fg:#1b1c1e; --muted:#5f6268;
  --border:#dcdde0; --field:#8b8e95; --surface:#ffffff; --surface2:#eeeff1;
  --accent:#d96a00; --accent-soft:#e3e4e7; --btn:#2b2d31; --btn-fg:#ffffff;
  --link:#a34f00; --danger:#b3261e; --ok:#1e7a3c;
  --warn:#7d5800; --warn-soft:#fff6dd;
  --key-bg:#fff6dd; --key-border:#d9b45a; --key-fg:#1b1c1e;
  --shadow:0 1px 2px rgba(0,0,0,.05);
  --radius:10px;"""
_DARK = """color-scheme:dark;
  --bg:#151617; --fg:#e8e9eb; --muted:#9da0a6;
  --border:#34363a; --field:#6c7077; --surface:#1e1f21; --surface2:#292b2e;
  --accent:#ff9a3c; --accent-soft:#3a3d42; --btn:#e2e3e6; --btn-fg:#1b1c1e;
  --link:#ffb061; --danger:#ff8278; --ok:#6fd08f;
  --warn:#e8b84a; --warn-soft:#33290f;
  --key-bg:#2c2510; --key-border:#8a6a20; --key-fg:#f6dfa8;
  --shadow:none;
  --radius:10px;"""
# Follows the system unless the visitor picked one (data-theme on <html>).
CSS = CSS.replace("/*PALETTE*/", f""":root{{{_LIGHT}}}
@media (prefers-color-scheme:dark){{:root{{{_DARK}}}}}
:root[data-theme=light]{{{_LIGHT}}}
:root[data-theme=dark]{{{_DARK}}}""")


def local_time(ts: str, seconds: bool = False) -> str:
    """A stored timestamp (UTC, ISO 8601) as this machine's local time. They used to be
    printed raw, so a Prague user read an export made a minute ago as an hour old --
    and took the server's clock for wrong."""
    try:
        dt = datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return ts or ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M")


def esc(x) -> str:
    return html.escape(str(x))


THEMES = {"auto": "Colours: system", "light": "Colours: light", "dark": "Colours: dark"}
_theme: ContextVar[str] = ContextVar("theme", default="auto")
_path: ContextVar[str] = ContextVar("path", default="")
PREFERENCE_AGE = 365 * 86400


class LangMiddleware:
    """Language and colours for the whole request, and which page it is.

    The two preferences live in cookies of their own, not in the session: that ends after
    30 idle minutes, and nobody wants to pick their language again at every sign-in."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            conn = HTTPConnection(scope)
            set_lang(conn.cookies.get("aimem_lang"))
            theme = conn.cookies.get("aimem_theme")
            _theme.set(theme if theme in THEMES else "auto")
            _path.set(scope.get("path", ""))
        await self.app(scope, receive, send)


def _switches() -> str:
    """Language and colours. Each a small form that works without JavaScript too."""
    def select(action, name, options, current, label):
        opts = "".join(f"<option value={k}{' selected' if k == current else ''}>{esc(v)}</option>"
                       for k, v in options.items())
        return (f"<form method=post action='{action}' class=inline><select name={name}"
                f" aria-label='{esc(label)}' onchange='this.form.submit()'>{opts}</select>"
                f"<noscript><button>OK</button></noscript></form>")
    themes = {k: t(v) for k, v in THEMES.items()}
    return ("<span class=switches>"
            + select("/theme", "theme", themes, _theme.get(), t("Colours"))
            + select("/lang", "lang", LANGS, get_lang(), t("Language")) + "</span>")


def _remember(request: Request, cookie: str, value: str) -> RedirectResponse:
    ref = urlsplit(request.headers.get("referer") or "/")
    # only the path: the header comes from the browser and must not lead elsewhere
    back = "/" + ref.path.lstrip("/") + (f"?{ref.query}" if ref.query else "")
    resp = RedirectResponse(back, status_code=303)
    resp.set_cookie(cookie, value, max_age=PREFERENCE_AGE, samesite="lax", httponly=True)
    return resp


async def set_language(request: Request):
    form = await request.form()
    code = form.get("lang") or request.path_params.get("code", "")
    return _remember(request, "aimem_lang", code if code in LANGS else DEFAULT_LANG)


async def set_theme(request: Request):
    theme = (await request.form()).get("theme", "")
    return _remember(request, "aimem_theme", theme if theme in THEMES else "auto")


# The red-panda logo (Ailurus is the red panda's genus). The tray keeps its own
# small icon in assets/ai-memory*.
ICON_FILE = Path(__file__).resolve().parents[1] / "assets" / "ailurus.svg"


@lru_cache(maxsize=1)
def app_icon() -> str:
    """The application icon, inline, from the SAME file the tray and the .desktop use.

    Inline rather than served as a route: it is under a kilobyte, it needs no request of
    its own, and it cannot 404 on a page that is otherwise fine. If the file is missing
    the header simply loses its picture -- an admin web that refuses to render because an
    icon is absent would be an absurd way to lose access to the memory."""
    try:
        svg = ICON_FILE.read_text(encoding="utf-8")
    except OSError:
        return ""
    return svg[svg.index("<svg"):] if "<svg" in svg else ""


FAVICON_FILE = ICON_FILE.parent / "ram-favicon.svg"


@lru_cache(maxsize=1)
def favicon_href() -> str:
    """The browser tab gets the RAM stick alone -- the whole panda is unreadable at
    16 px. A data: URI keeps it in the document, so it survives being opened from
    anywhere without another route to authorise."""
    try:
        icon = FAVICON_FILE.read_text(encoding="utf-8")
    except OSError:
        icon = app_icon()
    if not icon:
        return ""
    return "data:image/svg+xml;base64," + base64.b64encode(icon.encode()).decode()


APP_NAME = "Ailurus Memory"


def layout(title: str, body: str, banner: str = "", wide: bool = False) -> HTMLResponse:
    # darkreader-lock: this page has a dark scheme of its own. Without it the Dark Reader
    # extension repaints the light one, and choosing "light" seems to do nothing.
    fav = favicon_href()
    icon = app_icon()
    head = "" if title == t("Sign in") else (
        f"<header><div class=in><span class=brand>{icon}<span>{APP_NAME}</span>"
        f"<span class=ver>{esc(__version__)}</span></span>"
        f"<nav>{_nav_links()}</nav>"
        f"<span class=tools>{_switches()}{_logout_button()}</span></div></header>")
    return HTMLResponse(f"""<!doctype html><html lang={get_lang()} data-theme={_theme.get()}><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><meta name=darkreader-lock><title>{esc(title)} – {APP_NAME}</title>
{f'<link rel=icon href="{fav}">' if fav else ''}
<style>{CSS}</style></head><body>
{head}<main{" class=wide" if wide else ""}>{update_banner() if head else ""}{banner}{_subnav() if head else ""}{body}</main></body></html>""")


def cards(body: str) -> str:
    """Wrap every <h3> section of a page in a card. The pages are built as one string
    per page; this keeps them that way instead of threading markup through each one."""
    head, *parts = body.split("<h3")
    return head + "".join(f"<section class=card><h3{p}</section>" for p in parts)


# What belongs together: (heading, ((page, label, other addresses of that page), ...)).
# The first page is where the heading leads; more than one gives a second row of links.
NAV = (
    ("Overview", (("/", "Overview", ()),)),
    ("Memory", (("/memories", "All records", ("/memory",)),
                ("/search", "Try a search", ()), ("/graph", "Graph", ()),
                ("/namespaces", "Namespaces", ("/namespace",)), ("/tags", "Tags", ()),
                ("/deleted", "Deleted", ()))),
    ("Agents", (("/agents", "Agents and permissions", ()),
                ("/instructions", "AI instructions", ()),
                ("/usage", "Tool use", ()))),
    ("Upkeep", (("/upkeep", "Problems found", ()), ("/reminders", "Reminders", ()))),
    ("Settings", (("/settings", "Settings", ()), ("/passphrase", "Password", ()))),
)


def _on(page: str, others: tuple) -> bool:
    path = _path.get()
    return any(path == p or (p != "/" and path.startswith(p + "/")) for p in (page, *others))


def _nav_links() -> str:
    """The navigation, with the current section marked (by the request's address)."""
    out = []
    for heading, pages in NAV:
        here = " class=here" if any(_on(p, more) for p, _, more in pages) else ""
        out.append(f'<a href="{pages[0][0]}"{here}>{esc(t(heading))}</a>')
    return "".join(out)


def _subnav() -> str:
    for _, pages in NAV:
        if len(pages) > 1 and any(_on(p, more) for p, _, more in pages):
            return "<div class=subnav>" + "".join(
                f"<a href='{p}'{' class=here' if _on(p, more) else ''}>{esc(t(label))}</a>"
                for p, label, more in pages) + "</div>"
    return ""


def _logout_button() -> str:
    # POST, so a prefetch or an <img src=/logout> on another site cannot sign you out
    return (f"<form method=post action='/logout' class=inline>"
            f"<button class=ghost>{esc(t('Log out'))}</button></form>")


def backup_banner() -> str:
    """The one warning worth putting on every page a logged-in user sees.

    Everything else in here can wait until somebody goes looking for it. A backup that
    stopped happening cannot: it is discovered when it is needed, which is the one moment
    it cannot be fixed. Silent by design when no export is configured — see
    export.staleness for why warning about a backup nobody asked for is worse than not.
    """
    try:
        st = export.staleness(export.config(STORE), token=STORE.change_token())
    except Exception:
        return ""      # never let a warning break the page it is warning on
    if not st["stale"]:
        return ""
    msg = export.staleness_message(st)
    if st["state"] == "never":
        detail = t("Set a destination folder below and export once, so a restore is "
                   "something you have done rather than something you hope works.")
    else:
        detail = t("The schedule only runs while this admin web is up, which needs the "
                   "passphrase — so days the memory is never unlocked are days with no "
                   "backup.")
    return (f"<p class=banner><strong>{esc(t(msg) if st['state'] == 'never' else esc_msg(msg))}"
            f"</strong> {esc(detail)} <a href='/settings'>{esc(t('Settings'))}</a></p>")


def search_banner() -> str:
    """The meaning model is installed but does not work. The search goes on by words and
    looks healthy, so this has to be said."""
    from ai_memory.features import embed
    if not embed.last_error():
        return ""
    return (f"<p class=banner><strong>"
            f"{esc(t('Search by meaning does not work, so only words are searched.'))}</strong> "
            f"<code>{esc(embed.last_error())}</code></p>")


def update_banner() -> str:
    """A newer release, if the owner turned the update check on. Silent otherwise, and
    never allowed to break the page it sits on."""
    try:
        latest = updates.available(STORE) if STORE is not None else None
    except Exception:
        return ""
    if not latest:
        return ""
    return (f"<p class=banner><strong>{esc(t('A new version is available'))}: "
            f"Ailurus Memory {esc(latest)}</strong> ({esc(t('this one runs'))} {esc(__version__)}). "
            f"<a href='{esc(updates.release_url(latest))}' rel=noopener target=_blank>"
            f"{esc(t('Release notes'))}</a> · <a href='/settings#updates'>{esc(t('Settings'))}</a></p>")


def esc_msg(msg: str) -> str:
    """The stale message carries a number, so it cannot be a translation key on its own;
    translate the shape and put the number back."""
    import re
    m = re.match(r"The last backup is (\d+) (days|hours) old", msg)
    if not m:
        return esc(msg)
    n, unit = m.groups()
    shape = ("The last backup is {n} days old" if unit == "days"
             else "The last backup is {n} hours old")
    return esc(t(shape).format(n=n))


# A signed-in admin session ends after SESSION_MAX_AGE in any case and after
# SESSION_IDLE without a request. This is the admin web only: agents authenticate with
# their API keys on every request and are never "logged out" by any of this.
SESSION_MAX_AGE = 8 * 3600
SESSION_IDLE = 30 * 60


def authed(request: Request) -> bool:
    if request.session.get("auth") is not True:
        return False
    now = time.time()
    if now - float(request.session.get("seen", 0)) > SESSION_IDLE:
        request.session.pop("auth", None)
        return False
    request.session["seen"] = now
    return True


def csrf(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = secrets.token_hex(16)
        request.session["csrf"] = tok
    return tok


def csrf_field(request: Request) -> str:
    return f'<input type=hidden name=csrf value="{csrf(request)}">'


async def check_csrf(request: Request, form) -> bool:
    # compare_digest("", "") is True -- a session that never got a token must not
    # match a form that sends none
    tok = request.session.get("csrf", "")
    return bool(tok) and secrets.compare_digest(form.get("csrf", ""), tok)


def _err(msg: str, back_to: str | None = None) -> HTMLResponse:
    tail = f"<p><a href='{back_to}'>{esc(t('back'))}</a></p>" if back_to else ""
    return layout(t("Error"), f"<p class=danger>{esc(msg)}</p>{tail}")


# ---------- login ----------
# Throttling of wrong passphrases, per client address. The address is trustworthy
# since 1.2.0: it is the socket peer, or what a CONFIGURED trusted proxy reports --
# never a header the client wrote itself (netconf.resolve_client). Behind a proxy that
# is not configured as trusted every client shares the proxy's address, which turns
# this into the old global lock -- the safe direction to fail in.
LOGIN_FREE_ATTEMPTS = 5
LOGIN_MAX_WAIT = 900
_login_fails: dict[str, dict] = {}


def _client(request: Request) -> str:
    return (request.client.host if request.client else None) or "?"


def _login_wait(who: str) -> int:
    """Seconds until the next attempt from `who` is accepted, 0 when it is now."""
    f = _login_fails.get(who)
    return max(0, int(f["until"] - time.monotonic() + 0.999)) if f else 0


def _login_failed(who: str) -> None:
    f = _login_fails.setdefault(who, {"count": 0, "until": 0.0})
    f["count"] += 1
    over = f["count"] - LOGIN_FREE_ATTEMPTS
    if over >= 0:
        # 30 s, 60 s, 2 min, 4 min ... capped at 15 min
        f["until"] = time.monotonic() + min(LOGIN_MAX_WAIT, 30 * 2 ** over)
    if len(_login_fails) > 10000:  # bound the memory a scan of addresses can cost
        _login_fails.pop(next(iter(_login_fails)))


def _audit(event: str, who: str) -> None:
    print(f"[ai-memory admin] {event} from {who}", file=sys.stderr, flush=True)


async def login(request: Request):
    if request.method == "POST":
        form = await request.form()
        who = _client(request)
        if not await check_csrf(request, form):
            return layout(t("Sign in"), f"<p class=danger>{esc(t('CSRF token mismatch.'))}</p>"
                          + _login_form(request))
        wait = _login_wait(who)
        if wait:
            # Refused without even checking the passphrase: a correct guess during the
            # wait must not be distinguishable from a wrong one.
            msg = t("Too many wrong passphrases. Try again in {n} s.").format(n=wait)
            return layout(t("Sign in"), f"<p class=danger>{esc(msg)}</p>" + _login_form(request))
        # scrypt takes a noticeable fraction of a second; off the event loop, or every
        # login attempt would stall the MCP requests served by the same process
        if await run_in_threadpool(STORE.verify_master, form.get("password", "")):
            _login_fails.pop(who, None)
            _audit("admin login OK", who)
            request.session.clear()  # a fresh session on login: no fixation
            request.session.update(auth=True, seen=time.time())
            return RedirectResponse("/", status_code=303)
        _login_failed(who)
        _audit("admin login FAILED", who)
        return layout(t("Sign in"),
                      f"<p class=danger>{esc(t('Wrong passphrase.'))}</p>" + _login_form(request))
    if authed(request):
        return RedirectResponse("/", status_code=303)
    return layout(t("Sign in"), _login_form(request))


def _login_form(request: Request) -> str:
    """The sign-in page is the one screen shown to somebody who is not in yet, so it is
    where the application should say what it is. Logo large, chrome minimal."""
    return (f'<div class=signin>{app_icon()}'
            f'<h1>{APP_NAME}</h1><div class=muted>{esc(t("Administration"))} · {esc(__version__)}</div>'
            f'<form method=post action="/login">'
            f'{csrf_field(request)}<label>{esc(t("Master passphrase:"))}</label>'
            f'<input type=password name=password autofocus>'
            f'<button type=submit>{esc(t("Sign in "))}</button></form>'
            f'<p class=muted>{esc(t("Your address"))}: <code>{esc(_client(request))}</code></p>'
            f'{_switches()}</div>')


async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ---------- overview ----------
def _tile(value, label: str, href: str = "", cls: str = "") -> str:
    inner = f"<b{f' class={cls}' if cls else ''}>{esc(value)}</b><span>{esc(label)}</span>"
    return f"<a class=tile href='{href}'>{inner}</a>" if href else f"<div class=tile>{inner}</div>"


async def dashboard(request: Request):
    """How the memory is doing, and nothing to operate: that lives in the sections."""
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    records = STORE.list()
    spaces = {m["namespace"] for m in records}
    cfg = export.config(STORE)
    if cfg.get("last_error"):
        backup_tile = _tile(t("failed"), t("last export"), "/settings#backup", "danger")
    elif cfg.get("last_run"):
        backup_tile = _tile(local_time(cfg["last_run"]), t("last export"), "/settings#backup")
    else:
        backup_tile = _tile(t("never"), t("last export"), "/settings#backup", "warn")
    tiles = (_tile(len(records), t("records"), "/memories")
             + _tile(len(spaces), t("namespaces"), "/namespaces")
             + _tile(len(STORE.list_agents()), t("agents"), "/agents")
             + backup_tile)
    recent = "".join(
        f"<tr><td class=date>{esc(local_time(h['ts']))}</td>"
        f"<td class=name>{_record_link_if_live(h, records)}</td>"
        f"<td>{esc(t(h['action']))}</td><td>{esc(h['agent'])}</td>"
        f"<td class=muted>{esc(h.get('note', ''))}</td></tr>"
        for h in STORE.audit(limit=12))
    body = (f"<h2>{esc(t('Overview'))}</h2><div class=tiles>{tiles}</div>{_upkeep_line()}"
            f"<h3>{esc(t('Recent changes'))}</h3><div class=tablewrap><table><thead><tr>"
            f"<th>{esc(t('when'))}</th><th>{esc(t('record'))}</th><th>{esc(t('action'))}</th>"
            f"<th>{esc(t('who'))}</th><th>{esc(t('why'))}</th></tr></thead><tbody>"
            + (recent or f"<tr><td colspan=5>{esc(t('(empty so far)'))}</td></tr>")
            + "</tbody></table></div>")
    return layout(t("Overview"), body, banner=backup_banner() + search_banner())


def _record_link_if_live(h: dict, records: list[dict]) -> str:
    ref = f"{h['namespace']}/{h['name']}"
    if any(m["namespace"] == h["namespace"] and m["name"] == h["name"] for m in records):
        return _record_links([ref])
    return f"<span class=muted>{esc(ref)}</span>"


def _confirm(question: str) -> str:
    """An onsubmit handler. Encoded for JavaScript first and for HTML second: escaping for
    HTML alone let an apostrophe in a name end the string, and the form went unasked."""
    return esc(f"return confirm({json.dumps(question)})")


# ---------- agents and permissions ----------
async def agents_page(request: Request):
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    agents = STORE.list_agents()
    rows = ""
    rotate_warn = t("The current key stops working at once. Issue a new one for")
    for a in agents:
        rows += (f"<tr><td><strong>{esc(a['name'])}</strong></td>"
                 f"<td class=date>{esc(local_time(a['created'])[:10])}</td>"
                 f"<td class=date><form method=post action='/agents/rotate' class=inline "
                 f"onsubmit='{_confirm(rotate_warn + ' ' + a['name'] + '?')}'>"
                 f"{csrf_field(request)}<input type=hidden name=name value='{esc(a['name'])}'>"
                 f"<button>{esc(t('Rotate key'))}</button></form> "
                 f"<form method=post action='/agents/delete' class=inline "
                 f"onsubmit='{_confirm(t('Delete agent') + ' ' + a['name'] + '?')}'>"
                 f"{csrf_field(request)}<input type=hidden name=name value='{esc(a['name'])}'>"
                 f"<button class=danger>{esc(t('Delete'))}</button></form></td></tr>")
    perm_opts = "".join(f"<option value={p}>{p}</option>" for p in PERMS)
    # permissions on a name without records too: a "none" somebody set must be visible
    shown = [ns for ns, info in STORE.namespaces().items() if info["records"] or info["set"]]
    body = f"""<h2>{esc(t("Agents and keys"))}</h2>
<table><tr><th>{esc(t("Agent"))}</th><th>{esc(t("Created"))}</th><th></th></tr>
{rows or f'<tr><td colspan=3>{esc(t("(none)"))}</td></tr>'}</table>

<div class=card><h3>{esc(t("New agent"))}</h3>
<form method=post action="/agents/create">{csrf_field(request)}
{esc(t("Name:"))} <input name=name required>
<button>{esc(t("Create + issue key"))}</button><br>
<small>{esc(t("(default permissions: own=rw, shared=rw, others=r)"))}</small></form></div>

{_perm_matrix(request, agents, shown)}

<details><summary>{esc(t("Set a single permission manually (also for a namespace that does not exist yet)"))}</summary>
<form method=post action="/agents/perm">{csrf_field(request)}
{esc(t("agent"))} <input name=name required> {esc(t("on namespace"))} <input name=namespace required>
= <select name=perm>{perm_opts}</select> <button>{esc(t("Save"))}</button></form></details>
"""
    return layout(t("Agents and permissions"), body, wide=len(shown) + len(agents) > 7)


# ---------- tool use ----------
USAGE_WEEKS = (1, 4, 12, 26)


async def usage_page(request: Request):
    """Which tools agents call. Numbers only: features/usage.py keeps nothing else."""
    if not authed(request):
        return RedirectResponse("/login", 303)
    from ai_memory.server import server
    q = request.query_params
    weeks = int(q["weeks"]) if q.get("weeks") in map(str, USAGE_WEEKS) else 4
    data = await run_in_threadpool(usage.report, STORE, weeks, q.get("agent") or None)
    tools = data["tools"]
    offered = [x.name for x in server.mcp._tool_manager.list_tools()]
    total = sum(row["calls"] for row in tools.values())
    rows = ""
    for name in sorted({*offered, *tools}, key=lambda n: (-tools.get(n, {}).get("calls", 0), n)):
        row = tools.get(name, {"calls": 0, "refused": 0, "params": {}})
        params = ", ".join(f"{p} {n}" for p, n in
                           sorted(row["params"].items(), key=lambda kv: (-kv[1], kv[0])))
        share = f"{row['calls'] / total:.0%}" if total else ""
        rows += (f"<tr><td><code>{esc(name)}</code></td><td>{row['calls']}</td><td>{share}</td>"
                 f"<td>{row['refused'] or ''}</td><td class=muted>{esc(params)}</td></tr>")
    agents = "".join(f"<option{' selected' if a == q.get('agent') else ''}>{esc(a)}</option>"
                     for a in data["agents"])
    spans = "".join(f"<option value={w}{' selected' if w == weeks else ''}>{w}</option>"
                    for w in USAGE_WEEKS)
    since = (f"<p class=muted>{esc(t('Counted since'))} {esc(data['since'])}.</p>"
             if data["since"] else f"<p class=muted>{esc(t('Nothing counted yet.'))}</p>")
    intro = t("How often agents call each tool. Only numbers are kept, for half a year: "
              "no questions, no record names, no texts.")
    body = f"""<h2>{esc(t("Tool use"))}</h2><p class=muted>{esc(intro)}</p>{since}
<form method=get action=/usage>{esc(t("agent"))} <select name=agent>
<option value="">{esc(t("all"))}</option>{agents}</select>
{esc(t("weeks"))} <select name=weeks>{spans}</select> <button>{esc(t("Show"))}</button></form>
<table><thead><tr><th>{esc(t("tool"))}</th><th>{esc(t("calls"))}</th><th>{esc(t("share"))}</th>
<th>{esc(t("refused"))}</th><th>{esc(t("options used"))}</th></tr></thead><tbody>{rows}</tbody></table>"""
    return layout(t("Tool use"), body)


# ---------- namespaces ----------
def _access(ns: str, agents: list[dict]) -> str:
    """Who can use a namespace, in words: 'read and write: A, B; read: C'."""
    rw = [a["name"] for a in agents if STORE.can(a["name"], ns, "w")]
    ro = [a["name"] for a in agents
          if STORE.can(a["name"], ns, "r") and a["name"] not in rw]
    parts = []
    if rw:
        parts.append(f"<strong>{esc(t('read and write'))}</strong>: {esc(', '.join(rw))}")
    if ro:
        parts.append(f"<strong>{esc(t('read'))}</strong>: {esc(', '.join(ro))}")
    return "<br>".join(parts) or f"<span class=muted>{esc(t('nobody'))}</span>"


async def namespaces_page(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    agents = STORE.list_agents()
    rows = ""
    for ns, info in STORE.namespaces().items():
        if not (info["records"] or info["history"] or info["set"]) and ns != "shared":
            continue  # only an agent's name so far
        name = (f"<a href='/memories?ns={quote_plus(ns)}'>{esc(ns)}</a>" if info["records"]
                else f"<span class=muted>{esc(ns)}</span>")
        manage = (f"<span class=muted>{esc(t('built in'))}</span>" if ns == "shared" else
                  f"<a href='/namespace?ns={quote_plus(ns)}'>{esc(t('Rename or delete'))}</a>")
        rows += (f"<tr><td class=name>{name}</td><td>{info['records']}</td>"
                 f"<td>{_access(ns, agents)}</td><td>{manage}</td></tr>")
    flash = request.session.pop("ns_done", None)
    done = ""
    if flash:
        done = (f"<p class=ok>{esc(flash['text'])}</p><p class=muted>"
                f"{esc(t('The memory as it was before is saved in'))} "
                f"<code>{esc(flash['snapshot'])}</code></p>")
    hint = t("A namespace is a group of records with its own permissions. It is created by "
             "the first record written into it.")
    body = (f"<h2>{esc(t('Namespaces'))}</h2>{done}<p class=muted>{esc(hint)} "
            f"<a href='/agents'>{esc(t('Permissions'))}</a></p><div class=tablewrap><table>"
            f"<tr><th>{esc(t('Namespace'))}</th><th>{esc(t('Records'))}</th>"
            f"<th>{esc(t('who has access'))}</th><th></th></tr>{rows}</table></div>")
    return layout(t("Namespaces"), body)


async def namespace_page(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    return _namespace_response(request, request.query_params.get("ns", ""))


def _namespace_response(request: Request, ns: str, error: str = "") -> HTMLResponse:
    info = STORE.namespaces().get(ns)  # by its exact name, never one that is simplified to it
    if info is None or ns == "shared":
        return _err(t("There is no such namespace to change."), "/namespaces")
    err = f"<p class=danger>{esc(error)}</p>" if error else ""
    warn = ""
    if info["own"]:
        warn = t("This is the own namespace of {agents}: a record saved without naming a "
                 "namespace goes here, so the agent will create it again.").format(
            agents=", ".join(info["own"]))
        warn = f"<p class=warn>{esc(warn)}</p>"
    hidden = f"{csrf_field(request)}<input type=hidden name=ns value='{esc(ns)}'>"
    empty = not info["records"] and not info["history"]
    rename = "" if empty else (
        f"<section class=card><h3>{esc(t('Rename'))}</h3>"
        f"<p class=muted>{esc(t('Records move with their history, attachments and permissions, and links to them inside the memory are corrected. Text outside the memory that uses the old name (scripts, instructions of an agent) is not: change it yourself.'))}</p>"
        f"<form method=post action='/namespaces/rename'>{hidden}"
        f"<label>{esc(t('New name'))}</label><input name=new required autocomplete=off>"
        f"<p><button>{esc(t('Rename'))}</button></p></form></section>")
    if empty:
        text = t("Nothing is stored here. Deleting removes the permissions set for this name.")
    else:
        text = t("Deletes all {n} records with their attachments. You can bring the records back "
                 "under Memory, Deleted, but not their files.").format(n=info["records"])
    delete = "" if info["history"] and not info["records"] else (
        f"<section class=card><h3>{esc(t('Delete'))}</h3><p class=muted>{esc(text)}</p>"
        f"<form method=post action='/namespaces/delete'>{hidden}"
        f"<label>{esc(t('Type the name of the namespace to confirm'))}: <code>{esc(ns)}</code></label>"
        f"<input name=confirm required autocomplete=off>"
        f"<p><button class=danger>{esc(t('Delete the namespace'))}</button></p></form></section>")
    safety = t("Before either of these the whole memory is saved to a file on the server; "
               "Settings, Import a backup, puts it back.")
    count = t("{n} records").format(n=info["records"])
    history = ""
    if info["history"] and not info["records"]:
        count += ". " + t("Only the history of deleted records is left here.")
        history = (f"<p><a href='/deleted?ns={quote_plus(ns)}'>"
                   f"{esc(t('Deleted records of this namespace'))}</a></p>")
    body = (f"<h2>{esc(ns)}</h2>{err}<p>{esc(count)}</p>{history}<p>{_access(ns, STORE.list_agents())}</p>"
            f"{warn}<p class=muted>{esc(safety)}</p>{rename}{delete}"
            f"<p><a href='/namespaces'>← {esc(t('back'))}</a></p>")
    return layout(ns, body)


async def rename_namespace(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/namespaces")
    ns, new = form.get("ns", ""), (form.get("new") or "").strip()
    if not new:
        return _namespace_response(request, ns, t("Enter the new name."))
    try:
        done = await run_in_threadpool(namespaces.rename, STORE, ns, new)
    except Exception as e:
        return _namespace_response(request, ns, str(e))
    _audit(f"namespace {done['from']} renamed to {done['to']}", _client(request))
    text = t("{old} is now {new}: {n} records moved, links corrected in {refs}.").format(
        old=done["from"], new=done["to"], n=done["records"], refs=done["references"])
    request.session["ns_done"] = {"text": text, "snapshot": done["snapshot"]}
    return RedirectResponse("/namespaces", 303)


async def delete_namespace(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/namespaces")
    ns = form.get("ns", "")
    if ns not in STORE.namespaces() or (form.get("confirm") or "").strip() != ns:
        return _namespace_response(request, ns, t("The name does not match; nothing was deleted."))
    try:
        done = await run_in_threadpool(namespaces.delete, STORE, ns)
    except Exception as e:
        return _namespace_response(request, ns, str(e))
    _audit(f"namespace {done['namespace']} deleted", _client(request))
    text = t("{ns} deleted: {n} records, {files} attachments.").format(
        ns=done["namespace"], n=done["records"], files=done["attachments"])
    request.session["ns_done"] = {"text": text, "snapshot": done["snapshot"]}
    return RedirectResponse("/namespaces", 303)


# ---------- deleted records ----------
async def search_page(request: Request):
    """What an agent gets for a question, in what order and why. The list of records
    searches by words only, so this is the place to see the search the agents use."""
    if not authed(request):
        return RedirectResponse("/login", 303)
    from ai_memory.features import embed, semantic
    q = request.query_params.get("q", "").strip()
    names = [a["name"] for a in STORE.list_agents()]
    who = request.query_params.get("agent", "")
    who = who if who in names else ""
    hits = []
    if q:
        hits = await run_in_threadpool(partial(
            semantic.joined, STORE, q, limit=10, excerpt=300, places=10, agent=who or None,
            readable=(lambda ns: STORE.can(who, ns, "r")) if who else None))
    why = {"words": t("found by words"), "meaning": t("found by meaning"),
           "both": t("found by words and meaning")}
    items = []
    for h in hits:
        m = h.get("match")
        place = (f"<p class=hitplace>"
                 + (f"<strong>{esc(m['section'])}</strong><br>" if m.get("section") else "")
                 + f"<span class=muted>{esc(m['text'])}</span></p>") if m else ""
        items.append(
            f"<li><a href='/memory?{_qs(ns=h['namespace'], name=h['name'])}'>"
            f"{esc(h['namespace'])}/{esc(h['name'])}</a> <span class=muted>"
            f"{esc(why[h['found_by']])}, {esc(t('score'))} {h['score']}</span><br>"
            f"{esc(h['description'])}{place}</li>")
    found = (f"<ol class=hits>{''.join(items)}</ol>" if items else
             f"<p class=muted>{esc(t('Nothing found.'))}</p>" if q else "")
    options = f"<option value=''>{esc(t('all records'))}</option>" + "".join(
        f"<option{' selected' if n == who else ''}>{esc(n)}</option>" for n in names)
    missing = "" if embed.is_ready() else (
        f"<p class=muted>{esc(t('The meaning model is not installed, so only words are searched.'))}</p>")
    if embed.last_error():
        missing = search_banner()
    body = (f"<h2>{esc(t('Try a search'))}</h2>"
            f"<p class=muted>{esc(t('What an agent finds for a question, in what order and why.'))}</p>"
            f"<form method=get action='/search' class=filters>"
            f"<input name=q value='{esc(q)}' size=40 autofocus aria-label='{esc(t('Question'))}'"
            f" placeholder='{esc(t('Question'))}'> "
            f"<select name=agent aria-label='{esc(t('as the agent'))}'>{options}</select> "
            f"<button>{esc(t('Search'))}</button></form>{missing}{found}")
    return layout(t("Try a search"), body)


async def deleted_page(request: Request):
    """What was deleted and can be brought back. With ns and name: one record in full."""
    if not authed(request):
        return RedirectResponse("/login", 303)
    ns, rid = request.query_params.get("ns") or None, request.query_params.get("id")
    items = await run_in_threadpool(STORE.deleted, ns)
    if rid is not None:
        m = next((x for x in items if str(x["id"]) == rid), None)
        if m is None:
            return _err(t("There is no such deleted record."), "/deleted")
        title = f"{m['namespace']}/{m['name']}"
        shared = ("" if m["share"] is None else
                  f"<p class=muted>{esc(t('Only for these agents, also after it is restored:'))} "
                  f"{esc(', '.join(m['share']) or t('nobody'))}</p>")
        body = (f"<h2>{esc(title)}</h2><p class=muted>{esc(t('deleted'))} "
                f"{esc(local_time(m['deleted']))}, {esc(m['by'])}</p>"
                f"<p>{esc(m['description'])}</p>"
                f"<p class=muted>{esc(', '.join(m['tags']))}</p>{shared}"
                f"<form method=post action='/deleted/restore'>{csrf_field(request)}"
                f"<input type=hidden name=id value='{m['id']}'>"
                f"<p><button>{esc(t('Restore'))}</button> &nbsp;"
                f"<a href='/deleted'>{esc(t('back'))}</a></p></form>"
                f"<textarea class=editor rows=24 readonly aria-label='{esc(t('content'))}'>"
                f"\n{esc(m['content'])}</textarea>")
        return layout(title, body)
    rows = "".join(
        f"<tr><td>{_pick(str(m['id']), m['namespace'] + '/' + m['name'])}</td>"
        f"<td class=name><a href='/deleted?id={m['id']}'>"
        f"{esc(m['namespace'])}/{esc(m['name'])}</a><br>"
        f"<span class=muted>{esc(m['description'][:160])}</span></td>"
        f"<td>{esc(local_time(m['deleted']))}</td><td>{esc(m['by'])}</td></tr>" for m in items)
    flash = request.session.pop("restored", None) or {}
    done = f"<p class=ok>{esc(flash['ok'])}</p>" if flash.get("ok") else ""
    done += "".join(f"<p class=danger>{esc(e)}</p>" for e in flash.get("failed", []))
    only = (f"<p>{esc(t('Namespace'))}: <strong>{esc(ns)}</strong> · "
            f"<a href='/deleted'>{esc(t('show all'))}</a></p>" if ns else "")
    table = (f"<form method=post action='/deleted/restore'>{csrf_field(request)}"
             f"<div class=tablewrap><table><thead><tr><th>{_pick_all()}</th>"
             f"<th>{esc(t('record'))}</th><th>{esc(t('deleted'))}</th><th>{esc(t('who'))}</th>"
             f"</tr></thead><tbody>{rows}</tbody></table></div>"
             f"<p><button>{esc(t('Restore the ticked ones'))}</button></p></form>{PICK_JS}"
             if items else f"<p class=muted>{esc(t('Nothing deleted.'))}</p>")
    hint = t("A restored record comes back as it was before it was deleted, with its history "
             "and with the agents it was limited to. Attachments do not come back.")
    return layout(t("Deleted"), f"<h2>{esc(t('Deleted records'))}</h2>{done}"
                                f"<p class=muted>{esc(hint)}</p>{only}{table}")


def _restore_records(ids: list[str]) -> tuple[int, list[str]]:
    from ai_memory.features import semantic
    n, failed = 0, []
    for rid in ids:
        try:
            m = STORE.restore_deleted(int(rid))
        except Exception as e:
            failed.append(str(e))
            continue
        n += 1
        try:  # deleting dropped the vector; the record is back either way
            semantic.index_one(STORE, m["namespace"], m["name"], m["description"],
                               STORE.read(m["namespace"], m["name"])["content"],
                               pieces_later=STORE.vectors_in_background)
        except Exception:
            pass
    return n, failed


async def restore_deleted(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/deleted")
    n, failed = await run_in_threadpool(
        _restore_records, [str(x) for x in form.getlist("id")])
    if n:
        _audit(f"{n} deleted records restored", _client(request))
    # the session is a cookie, so only a few of the errors fit
    request.session["restored"] = {
        "ok": t("Records restored: {n}.").format(n=n) if n else "", "failed": failed[:5]}
    return RedirectResponse("/deleted", 303)


SEP = "|"  # separator inside checkbox values (does not occur in agent or namespace names)


def _effective(perms: dict, ns: str) -> tuple[str, bool]:
    """Return (permission, inherited_from_wildcard) for the given namespace."""
    if ns in perms:
        return perms[ns], False
    return perms.get("*", "none"), ns != "*"


def _perm_matrix(request: Request, agents: list[dict], namespaces: list[str]) -> str:
    """Agent x namespace matrix with R(ead) / W(rite) checkboxes.

    Shows the effective permission (including inheritance from '*'). Only cells that
    differ from the effective state are saved — inherited ones are not expanded into
    explicit entries until the user changes them.
    """
    # an agent's own namespace is its name as the store writes it, or the column would
    # show up twice ("claude" with the records, "Claude" with none)
    cols = ["*"] + list(dict.fromkeys(
        [*namespaces, "shared", *(slugify(a["name"]) for a in agents)]))
    head = "".join(f"<th>{esc(c)}</th>" for c in cols)
    rows, pairs = "", []
    for a in agents:
        cells = ""
        for ns in cols:
            perm, inherited = _effective(a.get("permissions", {}), ns)
            pair = f"{a['name']}{SEP}{ns}"
            pairs.append(pair)
            r = " checked" if perm in ("r", "rw") else ""
            w = " checked" if perm == "rw" else ""
            hint = f" title='{esc(t('inherited from *'))}'" if inherited else ""
            style = " style='opacity:.6'" if inherited else ""
            cells += (f"<td{hint}{style}>"
                      f"<label><input type=checkbox name=perm value='{esc(pair)}{SEP}r'{r}> "
                      f"{esc(t('R'))}</label> "
                      f"<label><input type=checkbox name=perm value='{esc(pair)}{SEP}w'{w}> "
                      f"{esc(t('W'))}</label></td>")
        rows += f"<tr><td><strong>{esc(a['name'])}</strong></td>{cells}</tr>"
    hidden = "".join(f"<input type=hidden name=pair value='{esc(p)}'>" for p in pairs)
    return (f"<div class=card><h3>{esc(t('Permissions'))}</h3>"
            f"<form method=post action='/agents/perms'>{csrf_field(request)}{hidden}"
            f"<div class=tablewrap><table class=matrix><tr><th>{esc(t('Agent'))}</th>{head}</tr>"
            f"{rows}</table></div>"
            f"<p><small><strong>{esc(t('R'))}</strong> {esc(t('= read'))}, "
            f"<strong>{esc(t('W'))}</strong> {esc(t('= write (turning on write turns on read too)'))}. "
            f"<strong>*</strong> {esc(t('column is the default permission for namespaces without '
                                        'their own setting; dimmed cells inherit from it.'))}"
            f"</small></p>"
            f"<button>{esc(t('Save permissions'))}</button></form></div>")


async def save_perms(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/agents")

    checked = set(form.getlist("perm"))
    current = {a["name"]: a.get("permissions", {}) for a in STORE.list_agents()}
    changed, errors = 0, []
    for pair in dict.fromkeys(form.getlist("pair")):
        agent, _, ns = pair.partition(SEP)
        if agent not in current:
            continue
        want_w = f"{pair}{SEP}w" in checked
        want_r = f"{pair}{SEP}r" in checked or want_w  # write without read makes no sense
        new = "rw" if want_w else ("r" if want_r else "none")
        old, _inherited = _effective(current[agent], ns)
        if new != old:
            try:
                STORE.set_permission(agent, ns, new)
                changed += 1
            except Exception as e:
                errors.append(f"{agent}/{ns}: {e}")
    if errors:
        return layout(t("Error"),
                      "<p class=danger>" + "<br>".join(esc(x) for x in errors) + "</p>"
                      f"<p>{esc(t('Changes saved:'))} {changed}</p>"
                      f"<p><a href='/agents'>{esc(t('back'))}</a></p>")
    return RedirectResponse("/agents", 303)


async def create_agent(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/agents")
    name = (form.get("name") or "").strip()
    try:
        key = STORE.add_agent(name)
    except Exception as e:
        return _err(str(e), "/agents")
    body = (f"<div class=card><h2>{esc(t('Agent'))} '{esc(name)}' {esc(t('created'))}</h2>"
            f"<p>{esc(t('API key (shown only now — save it and put it into the client):'))}</p>"
            f"<p class=key>{esc(key)}</p>"
            f"<p><a href='/agents'>{esc(t('Back'))}</a></p></div>")
    return layout(t("New agent"), body)


async def rotate_agent(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/agents")
    name = form.get("name", "")
    try:
        key = STORE.rotate_key(name)
    except KeyError:  # deleted in another tab
        return _err(t("No such agent."), "/agents")
    except Exception as e:
        return _err(str(e), "/agents")
    body = (f"<div class=card><h2>{esc(t('New key for'))} '{esc(name)}'</h2>"
            f"<p class=key>{esc(key)}</p>"
            f"<p>{esc(t('The old key stopped working. Update the client.'))}</p>"
            f"<p><a href='/agents'>{esc(t('Back'))}</a></p></div>")
    return layout(t("Key rotation"), body)


async def delete_agent(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/agents")
    name = form.get("name", "")
    STORE.remove_agent(name)
    ai_instructions.forget_agent(STORE, name)
    return RedirectResponse("/agents", 303)


async def set_perm(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/agents")
    try:
        STORE.set_permission(form.get("name", ""), form.get("namespace", ""), form.get("perm", ""))
    except KeyError:
        return _err(t("No such agent."), "/agents")
    except Exception as e:
        return _err(str(e), "/agents")
    return RedirectResponse("/agents", 303)


# ---------- master passphrase change ----------
def _pw_form(request: Request, msg: str = "") -> str:
    m = f"<p class=danger>{esc(msg)}</p>" if msg else ""
    return (f"<div class=card><h2>{esc(t('Change master passphrase'))}</h2>{m}"
            f"<form method=post action='/passphrase'>{csrf_field(request)}"
            f"<p>{esc(t('Current password:'))}<br>"
            f"<input type=password name=current style='width:20rem'></p>"
            f"<p>{esc(t('New password:'))}<br>"
            f"<input type=password name=new style='width:20rem'></p>"
            f"<p>{esc(t('New password again:'))}<br>"
            f"<input type=password name=confirm style='width:20rem'></p>"
            f"<button>{esc(t('Change password'))}</button></form>"
            f"<p><small>{esc(t('Data is not re-encrypted (fast). Running services keep working; '
                               'the new password applies from the next start. Losing the password '
                               '= irreversible loss of the memory.'))}</small></p></div>")


async def passphrase(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    if request.method == "GET":
        return layout(t("Password change"), _pw_form(request))
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/passphrase")
    cur, new, conf = form.get("current", ""), form.get("new", ""), form.get("confirm", "")
    if not STORE.verify_master(cur):
        return layout(t("Password change"), _pw_form(request, t("Current password does not match.")))
    if len(new) < 8:
        return layout(t("Password change"),
                      _pw_form(request, t("New password must be at least 8 characters.")))
    if new != conf:
        return layout(t("Password change"), _pw_form(request, t("New passwords do not match.")))
    STORE.change_passphrase(new)
    return layout(t("Password change"),
                  f"<div class=card><h2>{esc(t('Password changed'))} ✅</h2>"
                  f"<p>{esc(t('Use the new password when the services start next time. '
                              'Running services keep going unchanged.'))}</p>"
                  f"<p><a href='/'>{esc(t('Back'))}</a></p></div>")


# ---------- memory browser ----------
def _tag_links(tags: list[str], ns: str = "", type_: str = "") -> str:
    """Tags as click-through filters. Keeps the namespace/type already in effect, so
    clicking a tag narrows the current view instead of resetting it."""
    return " ".join(
        f"<a class=tag href='/memories?{_qs(ns=ns, type=type_, tag=tg)}'>{esc(tg)}</a>"
        for tg in tags)


def _qs(**params) -> str:
    return "&".join(f"{k}={quote_plus(v)}" for k, v in params.items() if v)


def _tag_parts(tag: str) -> list[str]:
    """Split a hierarchical tag into non-empty path segments."""
    return [p for p in tag.strip().lstrip("#").split("/") if p]


def _tag_matches(record_tags: list[str], want: str) -> bool:
    """Hierarchical prefix match: ``homelab`` matches ``homelab`` and ``homelab/*``."""
    want_parts = _tag_parts(want)
    if not want_parts:
        return True
    n = len(want_parts)
    return any(_tag_parts(tg)[:n] == want_parts for tg in record_tags)


def _build_tag_tree(records: list[dict]) -> dict:
    root: dict = {"children": {}, "records": set()}
    for m in records:
        key = (m["namespace"], m["name"])
        for tg in m.get("tags") or []:
            parts = _tag_parts(tg)
            if not parts:
                continue
            node = root
            for part in parts:
                node = node["children"].setdefault(part, {"children": {}, "records": set()})
                node["records"].add(key)
    return root


def _tag_tree_html(records: list[dict], ns: str, type_: str, tag: str, q: str) -> str:
    tree = _build_tag_tree(records)
    if not tree["children"]:
        return ""
    active = "/".join(_tag_parts(tag))

    def render_nodes(children: dict, prefix: str) -> str:
        items = []
        for seg in sorted(children):
            node = children[seg]
            full = f"{prefix}/{seg}" if prefix else seg
            cnt = len(node["records"])
            is_here = active == full
            href = f"/memories?{_qs(ns=ns, type=type_, tag=full, q=q)}"
            cls = "treeitem here" if is_here else "treeitem"
            if node["children"]:
                is_open = is_here or active.startswith(full + "/")
                inner = render_nodes(node["children"], full)
                items.append(
                    f"<li><details class=treebranch{' open' if is_open else ''}>"
                    f"<summary><a class='{cls}' href='{href}'><span>{esc(seg)}</span>"
                    f"<span class=treecnt>{cnt}</span></a></summary>"
                    f"<ul>{inner}</ul></details></li>")
            else:
                items.append(
                    f"<li class=treeleaf><a class='{cls}' href='{href}'>"
                    f"<span>{esc(seg)}</span><span class=treecnt>{cnt}</span></a></li>")
        return "".join(items)

    all_href = f"/memories?{_qs(ns=ns, type=type_, q=q)}"
    all_cls = "treeitem here" if not active else "treeitem"
    return (
        f"<aside class=tagtree aria-label='{esc(t('Folders'))}'>"
        f"<h3>{esc(t('Folders'))}</h3>"
        f"<ul><li><a class='{all_cls}' href='{all_href}'><span>{esc(t('All'))}</span>"
        f"<span class=treecnt>{len(records)}</span></a></li>"
        f"{render_nodes(tree['children'], '')}</ul></aside>")


def _filter_bar(namespaces: list[str], types: list[str], tags: dict[str, int],
                ns: str, type_: str, tag: str, q: str,
                tag_prefix_count: int | None = None) -> str:
    def opts(values, current, any_label):
        out = [f"<option value=''>{esc(any_label)}</option>"]
        if values is tags and current and current not in tags:
            cnt = f" ({tag_prefix_count})" if tag_prefix_count is not None else ""
            out.append(f"<option value='{esc(current)}' selected>{esc(current)}{cnt}</option>")
        for v in values:
            label = f"{v} ({tags[v]})" if values is tags else v
            sel = " selected" if v == current else ""
            out.append(f"<option value='{esc(v)}'{sel}>{esc(label)}</option>")
        return "".join(out)

    active = _qs(ns=ns, type=type_, tag=tag, q=q)
    clear = (f" · <a href='/memories'>{esc(t('clear filters'))}</a>") if active else ""
    return (f"<form method=get action='/memories' class=filters>"
            f"<input name=q value='{esc(q)}' placeholder='{esc(t('search…'))}' size=24>"
            f"<label>{esc(t('namespace'))} <select name=ns>"
            f"{opts(namespaces, ns, t('(any)'))}</select></label> "
            f"<label>{esc(t('type'))} <select name=type>"
            f"{opts(types, type_, t('(any)'))}</select></label> "
            f"<label>{esc(t('tag'))} <select name=tag>"
            f"{opts(tags, tag, t('(any)'))}</select></label> "
            f"<button type=submit>{esc(t('Filter'))}</button>{clear}</form>")


# Expanding a row is the only thing on this page that needs a script. Kept inline and
# tiny on purpose: the admin runs on localhost with a strict no-external-assets rule,
# and without JS the table still lists everything — only the expander stops working.
ROW_TOGGLE_JS = """<script>
document.addEventListener('click', function (e) {
  var b = e.target.closest('.expander'); if (!b) return;
  var row = document.getElementById(b.dataset.target);
  var open = row.hasAttribute('hidden');
  if (open) { row.removeAttribute('hidden'); } else { row.setAttribute('hidden', ''); }
  b.textContent = open ? '\u25be' : '\u25b8';
  b.setAttribute('aria-expanded', open ? 'true' : 'false');
});
</script>"""

# Sorting by a column header, in the browser. Each record is two rows (the record and
# its hidden detail row), so they move as a pair. A cell's data-sort, when present, is
# the value to sort by (an ISO date, a character count); otherwise its text. Without JS
# the table keeps the server's order (newest first) and nothing else is lost.
SORT_JS = """<script>
document.addEventListener('click', function (e) {
  var th = e.target.closest('th.sortable'); if (!th) return;
  var table = th.closest('table'), body = table.tBodies[0];
  var col = Array.prototype.indexOf.call(th.parentNode.children, th);
  var asc = th.getAttribute('aria-sort') !== 'ascending';
  table.querySelectorAll('th.sortable').forEach(function (h) { h.removeAttribute('aria-sort'); });
  th.setAttribute('aria-sort', asc ? 'ascending' : 'descending');
  var key = function (tr) {
    var c = tr.children[col]; return c.hasAttribute('data-sort') ? c.dataset.sort : c.textContent.trim();
  };
  var pairs = Array.prototype.filter.call(body.rows, function (r) { return r.classList.contains('rec'); })
    .map(function (r) { return [r, r.nextElementSibling]; });
  pairs.sort(function (a, b) {
    var x = key(a[0]), y = key(b[0]), nx = parseFloat(x), ny = parseFloat(y);
    var d = (!isNaN(nx) && !isNaN(ny) && String(nx) === x && String(ny) === y)
      ? nx - ny : x.localeCompare(y, undefined, {sensitivity: 'base'});
    return asc ? d : -d;
  });
  pairs.forEach(function (p) { body.appendChild(p[0]); if (p[1]) body.appendChild(p[1]); });
});
</script>"""


def _ago(days: float) -> str:
    """'3 days ago' / '4 months ago' -- how long since, readable at a glance."""
    if days < 1:
        return t("today")
    if days < 60:
        return t("{n} d ago").format(n=int(days))
    return t("{n} mo ago").format(n=int(days // 30))


def _size_text(size: int | None) -> str:
    """Content length, for the detail row. Past FULL_READ_LIMIT memory_read hands back
    only the outline, so those records are worth a split or at least headings."""
    if size is None:
        return ""
    shown = f"{size / 1000:.1f}k" if size >= 1000 else str(size)
    text = esc(t("{n} characters").format(n=size)) + f" ({esc(shown)})"
    if size >= FULL_READ_LIMIT:
        text += (f" · <span class=stale>"
                 f"{esc(t('over the limit: memory_read returns only the outline'))}</span>")
    return text


def _row_marks(m: dict, size: int | None) -> str:
    """Small signs beside a name in the list, for what used to have a column of its own
    (dropped 2026-11-17 so name, description, tags and updated get the room): a lock for
    narrowed sharing, a warning for a record past the full-read limit, an hourglass for
    a verification older than STALE_AFTER_DAYS. Ordinary records carry none; the full
    values are in the row's detail."""
    out = []
    share = m.get("share")
    if share is not None:
        who = t("nobody") if not share else t("{n} agents").format(n=len(share))
        cls = " class=warn" if not share else ""
        out.append(f"<span{cls} title='{esc(t('visible to'))}: {esc(who)}'>🔒</span>")
    if size is not None and size >= FULL_READ_LIMIT:
        out.append(f"<span class=stale title='{esc(t('over the limit: memory_read returns only the outline'))}'>⚠</span>")
    v = m.get("verified")
    age = _age_days(v) if v else None
    if age is not None and age >= lint.STALE_AFTER_DAYS:
        out.append(f"<span class=stale title='{esc(t('checked'))}: {esc(_ago(age))}'>⏳</span>")
    return (" " + " ".join(out)) if out else ""


def _verified_detail(m: dict) -> str:
    v = m.get("verified")
    if not v:
        return (f"<span class=muted>{esc(t('never — nobody has confirmed this record '
                                          'against reality'))}</span>")
    age = _age_days(v)
    how_old = f" ({int(age)} {esc(t('days ago'))})" if age is not None else ""
    return f"{esc(local_time(v))}{how_old} · {esc(m.get('verified_by') or '?')}"


def _age_days(ts: str) -> float | None:
    try:
        when = datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - when).total_seconds() / 86400


def _detail_row(m: dict, rid: str, cols: int, size: int | None = None) -> str:
    """The expanded view of one record: the parameters that do not fit the table,
    read-only. Editing happens on the record's own page — this is for looking."""
    tags = _tag_links(m.get("tags") or []) or f"<span class=muted>{esc(t('(no tags)'))}</span>"
    share = m.get("share")
    if share is None:
        who = esc(t("everyone allowed by the namespace ACL"))
    elif not share:
        who = esc(t("nobody — the record is hidden from every agent"))
    else:
        who = esc(", ".join(share))
    link = f"/memory?ns={quote_plus(m['namespace'])}&name={quote_plus(m['name'])}"
    return (f"<tr class=detail id='{rid}' hidden><td colspan={cols}>"
            f"<div class=detailbox>"
            f"<p><em>{esc(m['description'])}</em></p>"
            f"<p><strong>{esc(t('type'))}</strong> {esc(m['type'])}</p>"
            f"<p><strong>{esc(t('tags'))}</strong> {tags}</p>"
            f"<p><strong>{esc(t('visible to'))}</strong> {who}</p>"
            f"<p><strong>{esc(t('checked'))}</strong> {_verified_detail(m)}</p>"
            f"<p><strong>{esc(t('size'))}</strong> {_size_text(size)}</p>"
            f"<p><strong>{esc(t('author'))}</strong> {esc(m['author'])} · "
            f"<strong>{esc(t('last'))}</strong> {esc(m['updated_by'])} "
            f"{esc(t('at'))} {esc(local_time(m['updated']))}</p>"
            f"<p><a href='{link}'>{esc(t('Open and edit →'))}</a></p>"
            f"</div></td></tr>")


async def memories(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    ns = request.query_params.get("ns", "")
    type_ = request.query_params.get("type", "")
    tag = request.query_params.get("tag", "")
    q = request.query_params.get("q", "").strip()

    if q:
        # full-text goes through search(), which ranks by score; tag filtering is
        # applied below as a hierarchical prefix match (e.g. homelab -> homelab/*)
        base_items = STORE.search(q, namespaces=[ns] if ns else None, limit=None if tag else 500,
                                  type=type_ or None)
    else:
        base_items = STORE.list(ns or None, type=type_ or None)
    items = ([m for m in base_items if _tag_matches(m.get("tags") or [], tag)]
             if tag else list(base_items))
    if q:
        items = items[:500]
    everything = STORE.list()
    namespaces = sorted({m["namespace"] for m in everything})
    types = sorted({m["type"] for m in everything})
    tag_prefix_count = (sum(1 for m in base_items if _tag_matches(m.get("tags") or [], tag))
                        if tag else None)

    sizes = STORE.sizes()
    cols = 5
    body_rows = []
    for i, m in enumerate(items):
        rid = f"d{i}"
        link = f"/memory?ns={quote_plus(m['namespace'])}&name={quote_plus(m['name'])}"
        tags = m.get("tags") or []
        size = sizes.get((m['namespace'], m['name']))
        # tags as chips that filter the table; the current namespace/type filter is kept
        tags_html = _tag_links(tags, ns, type_) or "<span class=muted>—</span>"
        body_rows.append(
            f"<tr class=rec><td><button type=button class=expander data-target='{rid}'"
            f" aria-expanded=false title='{esc(t('show detail'))}'>\u25b8</button></td>"
            f"<td class=name data-sort='{esc(m['namespace'] + '/' + m['name'])}'>"
            f"<span class=muted>{esc(m['namespace'])}/</span>"
            f"<a href='{link}'>{esc(m['name'])}</a>{_row_marks(m, size)}</td>"
            f"<td class=desc><div class=clamp>{esc(m['description'])}</div></td>"
            f"<td class=tags data-sort='{esc(' '.join(tags))}'>{tags_html}</td>"
            f"<td class=date data-sort='{esc(m['updated'])}'>{esc(local_time(m['updated']))}</td></tr>")
        body_rows.append(_detail_row(m, rid, cols, size))
    rows = "".join(body_rows) or f"<tr><td colspan={cols}>{esc(t('(nothing)'))}</td></tr>"

    def th(label: str, sortable: bool = True) -> str:
        if not sortable:
            return f"<th>{esc(label)}</th>"
        return f"<th class=sortable title='{esc(t('click to sort'))}'>{esc(label)}</th>"

    title = t("Memory: all") if not (ns or type_ or tag or q) else t("Memory: filtered")
    count = t("{n} of {total} records").format(n=len(items), total=len(everything))
    table_block = (f"<p class=muted>{esc(count)}</p>"
                   f"<div class=tablewrap><table><thead><tr><th></th>{th(t('name'))}"
                   f"{th(t('description'), False)}"
                   f"{th(t('tags'))}"
                   f"{th(t('updated'))}</tr></thead>"
                   f"<tbody>{rows}</tbody></table></div>")
    sidebar = _tag_tree_html(base_items, ns, type_, tag, q)
    main_block = (f"<div class=memlayout>{sidebar}<div class=memmain>{table_block}</div></div>"
                  if sidebar else table_block)
    body = (f"<h2>{esc(title)}</h2>"
            f"{_filter_bar(namespaces, types, STORE.known_tags(), ns, type_, tag, q, tag_prefix_count)}"
            f"{main_block}{ROW_TOGGLE_JS}{SORT_JS}")
    return layout(title, body, wide=True)


# ---------- attachments ----------
def _as_attachment(filename: str) -> str:
    """Content-Disposition for any file name. A header holds Latin-1 only, so the real name
    goes into `filename*` (RFC 6266) and `filename` is a plain copy for old clients."""
    name = re.sub(r"[\x00-\x1f\x7f]", "_", filename)
    plain = re.sub(r'[^ -~]|["\\]', "_", name)
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='', errors='replace')}"


async def attachment_download(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    ns = request.query_params.get("ns", "")
    name = request.query_params.get("name", "")
    att = request.query_params.get("id", "")
    try:
        meta, data = STORE.attachment(ns, name, att)
    except Exception as e:
        return _err(str(e), "/memories")
    filename = meta.get("filename", "attachment")
    return Response(
        data, media_type=meta.get("mime") or "application/octet-stream",
        headers={
            # `attachment` and a quoted filename: an attachment is arbitrary
            # user-supplied content, and rendering it inline would let an uploaded
            # .html or .svg run script in the admin session's origin.
            "Content-Disposition": _as_attachment(filename),
            "X-Content-Type-Options": "nosniff",
        })


async def attachment_upload(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    limit = transfer.max_bytes()
    declared = request.headers.get("content-length", "")
    if declared.isascii() and declared.isdigit() and int(declared) > limit + 1024 * 1024:
        return _err(t("The file is too large."), "/memories")
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("Invalid request (CSRF)."), "/memories")
    ns, name = form.get("ns", ""), form.get("name", "")
    upload = form.get("file")
    if upload is None or not getattr(upload, "filename", ""):
        return _err(t("No file chosen."), f"/memory?ns={quote_plus(ns)}&name={quote_plus(name)}")
    data = await upload.read(limit + 1)
    if len(data) > limit:
        return _err(t("The file is too large."),
                    f"/memory?ns={quote_plus(ns)}&name={quote_plus(name)}")
    try:
        STORE.attach(ns, name, data=data, filename=upload.filename,
                     agent="user", mime=upload.content_type or "application/octet-stream",
                     description=form.get("description", "").strip(), _trusted=True)
    except Exception as e:
        return _err(str(e), f"/memory?ns={quote_plus(ns)}&name={quote_plus(name)}")
    return RedirectResponse(
        f"/memory?ns={quote_plus(ns)}&name={quote_plus(name)}&saved=1", 303)


async def attachment_delete(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("Invalid request (CSRF)."), "/memories")
    ns, name = form.get("ns", ""), form.get("name", "")
    try:
        STORE.detach(ns, name, form.get("id", ""), agent="user", _trusted=True)
    except Exception as e:
        return _err(str(e), f"/memory?ns={quote_plus(ns)}&name={quote_plus(name)}")
    return RedirectResponse(
        f"/memory?ns={quote_plus(ns)}&name={quote_plus(name)}&saved=1", 303)


# ---------- tag administration ----------
async def tags_page(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    known = STORE.known_tags()
    rows = "".join(
        f"<tr><td><a href='/memories?tag={quote_plus(tg)}'>{esc(tg)}</a></td><td>{n}</td>"
        f"<td><form method=post action='/tags/rename' class=inline>{csrf_field(request)}"
        f"<input type=hidden name=old value='{esc(tg)}'>"
        f"<input name=new placeholder='{esc(t('new name'))}' required>"
        f"<button type=submit>{esc(t('Rename'))}</button></form>"
        f"<form method=post action='/tags/delete' class=inline"
        f" onsubmit=\"return confirm('{esc(t('Remove this tag from all records?'))}')\">"
        f"{csrf_field(request)}<input type=hidden name=tag value='{esc(tg)}'>"
        f"<button type=submit class=danger>{esc(t('Delete'))}</button></form></td></tr>"
        for tg, n in known.items()) or f"<tr><td colspan=3>{esc(t('(nothing)'))}</td></tr>"
    hint = t("Renaming onto an existing tag merges the two. Deleting removes the tag "
             "from every record; the records themselves stay.")
    body = (f"<h2>{esc(t('Tags'))}</h2>"
            f"<p class=muted>{esc(hint)}</p>"
            f"<table><tr><th>{esc(t('tag'))}</th><th>{esc(t('records'))}</th>"
            f"<th>{esc(t('actions'))}</th></tr>{rows}</table>"
            )
    return layout(t("Tags"), body)


async def rename_tag(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/tags")
    old, new = form.get("old", "").strip(), form.get("new", "").strip()
    if not old or not new:
        return _err(t("Both the old and the new tag name are required."), "/tags")
    try:
        STORE.rename_tag(old, new)
    except Exception as e:
        return _err(str(e), "/tags")
    return RedirectResponse("/tags", 303)


async def delete_tag(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/tags")
    try:
        STORE.delete_tag(form.get("tag", ""))
    except Exception as e:
        return _err(str(e), "/tags")
    return RedirectResponse("/tags", 303)


def _human_size(n: int) -> str:
    for unit in ("B", "kB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def _attachments_panel(request: Request, ns: str, name: str) -> str:
    """Files attached to this record: preview, download, remove, upload.

    Images are shown inline as data: URIs rather than through a second request. The
    bytes are decrypted in memory either way, and this keeps the attachment out of any
    URL, cache or proxy log — the store goes to some trouble to keep content off disk
    in the clear, and a preview endpoint that serves it over a guessable URL would
    undo part of that.
    """
    try:
        items = STORE.attachments(ns, name)
    except Exception:
        return ""

    rows = []
    for a in items:
        dl = (f"/memory/attachment?ns={quote_plus(ns)}&name={quote_plus(name)}"
              f"&id={quote_plus(a['id'])}")
        preview = ""
        if (a.get("mime") or "").startswith("image/") and a["bytes"] <= 2_000_000:
            try:
                _, data = STORE.attachment(ns, name, a["id"])
                b64 = base64.b64encode(data).decode()
                preview = (f"<a href='{dl}'><img class=thumb "
                           f"src='data:{esc(a['mime'])};base64,{b64}' "
                           f"alt='{esc(a['filename'])}'></a>")
            except Exception:
                preview = ""
        rows.append(
            f"<tr><td>{preview}</td>"
            f"<td><a href='{dl}'>{esc(a['filename'])}</a><br>"
            f"<span class=muted>{esc(a.get('description') or '')}</span></td>"
            f"<td class=muted>{esc(a.get('mime') or '')}</td>"
            f"<td class=num>{esc(_human_size(a['bytes']))}</td>"
            f"<td class=muted>{esc(local_time(a.get('created') or '')[:10])}<br>{esc(a.get('author') or '')}</td>"
            f"<td><form method=post action='/memory/attachment/delete' class=inline"
            f" onsubmit=\"return confirm('{esc(t('Delete this attachment?'))}')\">"
            f"{csrf_field(request)}"
            f"<input type=hidden name=ns value='{esc(ns)}'>"
            f"<input type=hidden name=name value='{esc(name)}'>"
            f"<input type=hidden name=id value='{esc(a['id'])}'>"
            f"<button type=submit class=danger>{esc(t('Delete'))}</button></form></td></tr>")

    table = ("<table><tr><th></th><th>" + esc(t("file")) + "</th><th>" + esc(t("type"))
             + "</th><th>" + esc(t("size")) + "</th><th>" + esc(t("added"))
             + "</th><th></th></tr>" + "".join(rows) + "</table>") if rows else (
        f"<p class=muted>{esc(t('Nothing attached yet.'))}</p>")

    return f"""
<h3>{esc(t('Attachments'))} ({len(items)})</h3>
{table}
<form method=post action="/memory/attachment/upload" enctype="multipart/form-data">
{csrf_field(request)}
<input type=hidden name=ns value="{esc(ns)}"><input type=hidden name=name value="{esc(name)}">
<p><input type=file name=file required>
<input name=description placeholder="{esc(t('what it shows (optional)'))}" size=40>
<button type=submit>{esc(t('Attach'))}</button></p>
</form>
"""


MEMORY_EDITOR_JS = r"""<script>
(function () {
  var metaEl = document.getElementById('mem-meta');
  var ta = document.getElementById('mem-content');
  if (!metaEl || !ta) return;
  var meta = JSON.parse(metaEl.textContent);
  var i18n = meta.i18n || {};
  var wrap = document.getElementById('edwrap');
  var preview = document.getElementById('mem-preview');
  var acBox = document.getElementById('wiki-ac');
  var placeholders = new Set(meta.placeholders || []);

  var byFull = Object.create(null);
  var byName = Object.create(null);
  (meta.records || []).forEach(function (r) {
    var key = r.ns + '/' + r.name;
    byFull[key] = r;
    byFull[key.toLowerCase()] = byFull[key.toLowerCase()] || r;
    if (!byName[r.name]) byName[r.name] = [];
    byName[r.name].push(r);
  });

  function escHtml(s) {
    return String(s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function resolveLink(rawTarget) {
    var target = rawTarget.trim();
    if (!target || placeholders.has(target.toLowerCase())) return null;
    if (target.indexOf('/') >= 0) {
      return byFull[target] || byFull[target.toLowerCase()] || false;
    }
    var list = byName[target] || byName[target.toLowerCase()] || [];
    if (list.length === 0) return false;
    for (var i = 0; i < list.length; i++) {
      if (list[i].ns === meta.ns) return list[i];
    }
    for (var j = 0; j < list.length; j++) {
      if (list[j].ns === 'shared') return list[j];
    }
    if (list.length === 1) return list[0];
    return false;
  }

  function renderInline(text) {
    var codes = [];
    var s = text.replace(/`([^`\n]+)`/g, function (_, c) {
      var idx = codes.length;
      codes.push('<code>' + escHtml(c) + '</code>');
      return '\x00C' + idx + '\x00';
    });
    var links = [];
    s = s.replace(/\[\[([^\[\]\n]+)\]\]/g, function (m, inner) {
      var parts = inner.split('|');
      var target = parts[0].trim();
      var label = (parts.length > 1 ? parts.slice(1).join('|') : target).trim();
      if (!target || placeholders.has(target.toLowerCase())) {
        var pi = links.length;
        links.push('<code>' + escHtml(m) + '</code>');
        return '\x00L' + pi + '\x00';
      }
      var hit = resolveLink(target);
      var idx = links.length;
      if (hit) {
        var href = '/memory?ns=' + encodeURIComponent(hit.ns) + '&name=' + encodeURIComponent(hit.name);
        links.push('<a class="wikilink" href="' + escHtml(href) + '" title="' + escHtml(hit.ns + '/' + hit.name) + '">' + escHtml(label) + '</a>');
      } else {
        links.push('<span class="wikilink broken" title="' + escHtml(i18n.brokenLink || 'Broken link') + '">' + escHtml(label) + '</span>');
      }
      return '\x00L' + idx + '\x00';
    });
    s = escHtml(s);
    s = s.replace(/\[([^\]\n]+)\]\(([^)\s\x00]+)\)/g, function (m, label, url) {
      var safe = /^(?:https?:\/\/|mailto:|\/(?![\/\\]))/i.test(url);
      if (!safe) return m;
      return '<a href="' + url + '" rel="noopener noreferrer">' + label + '</a>';
    });
    s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/~~([^~\n]+)~~/g, '<del>$1</del>');
    s = s.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
    s = s.replace(/\x00L(\d+)\x00/g, function (_, i) { return links[Number(i)]; });
    s = s.replace(/\x00C(\d+)\x00/g, function (_, i) { return codes[Number(i)]; });
    return s;
  }

  function renderMarkdown(src) {
    var text = String(src || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n');
    var blocks = [];
    text = text.replace(/```([^\n]*)\n([\s\S]*?)```/g, function (_, lang, code) {
      var idx = blocks.length;
      blocks.push('<pre><code>' + escHtml(code.replace(/\n$/, '')) + '</code></pre>');
      return '\n\x00B' + idx + '\x00\n';
    });
    var lines = text.split('\n');
    var out = [];
    var i = 0;
    while (i < lines.length) {
      var line = lines[i];
      if (!line.trim()) { i++; continue; }
      var bm = line.match(/^\x00B(\d+)\x00$/);
      if (bm) { out.push(blocks[Number(bm[1])]); i++; continue; }
      var hm = line.match(/^(#{1,6})\s+(.+)$/);
      if (hm) {
        var lvl = hm[1].length;
        out.push('<h' + lvl + '>' + renderInline(hm[2]) + '</h' + lvl + '>');
        i++; continue;
      }
      if (/^(?:---+|\*\*\*+|___+)\s*$/.test(line)) { out.push('<hr>'); i++; continue; }
      if (/^>\s?/.test(line)) {
        var q = [];
        while (i < lines.length && /^>\s?/.test(lines[i])) {
          q.push(lines[i].replace(/^>\s?/, ''));
          i++;
        }
        out.push('<blockquote>' + q.map(renderInline).join('<br>') + '</blockquote>');
        continue;
      }
      if (line.indexOf('|') >= 0 && i + 1 < lines.length && /^\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i + 1])) {
        var splitRow = function (r) {
          return r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(function (c) { return c.trim(); });
        };
        var head = splitRow(line);
        i += 2;
        var tbody = [];
        while (i < lines.length && lines[i].indexOf('|') >= 0 && lines[i].trim()) {
          tbody.push('<tr>' + splitRow(lines[i]).map(function (c) { return '<td>' + renderInline(c) + '</td>'; }).join('') + '</tr>');
          i++;
        }
        out.push('<table><thead><tr>' + head.map(function (c) { return '<th>' + renderInline(c) + '</th>'; }).join('') + '</tr></thead><tbody>' + tbody.join('') + '</tbody></table>');
        continue;
      }
      if (/^\s*[-*+]\s+/.test(line)) {
        var ul = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          ul.push('<li>' + renderInline(lines[i].replace(/^\s*[-*+]\s+/, '')) + '</li>');
          i++;
        }
        out.push('<ul>' + ul.join('') + '</ul>');
        continue;
      }
      if (/^\s*\d+\.\s+/.test(line)) {
        var ol = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          ol.push('<li>' + renderInline(lines[i].replace(/^\s*\d+\.\s+/, '')) + '</li>');
          i++;
        }
        out.push('<ol>' + ol.join('') + '</ol>');
        continue;
      }
      var para = [];
      while (i < lines.length && lines[i].trim() && !/^(?:#{1,6}\s|>\s?|\x00B\d+\x00$|\s*[-*+]\s|\s*\d+\.\s|---+$|\*\*\*+$|___+$)/.test(lines[i])) {
        para.push(lines[i]);
        i++;
      }
      if (!para.length) { para.push(lines[i]); i++; }
      out.push('<p>' + para.map(renderInline).join('<br>') + '</p>');
    }
    return out.join('\n');
  }

  function updatePreview() {
    preview.innerHTML = renderMarkdown(ta.value);
  }

  var MODE_KEY = 'aimem_editor_mode';
  function setMode(mode) {
    if (mode !== 'edit' && mode !== 'split' && mode !== 'preview') mode = 'edit';
    wrap.className = 'edwrap mode-' + mode;
    document.querySelectorAll('.edmode').forEach(function (b) {
      b.classList.toggle('active', b.dataset.mode === mode);
    });
    if (mode !== 'edit') updatePreview();
    try { localStorage.setItem(MODE_KEY, mode); } catch (_) {}
  }

  var savedMode = 'edit';
  try { savedMode = localStorage.getItem(MODE_KEY) || 'edit'; } catch (_) {}
  setMode(savedMode);

  document.querySelectorAll('.edmode').forEach(function (b) {
    b.addEventListener('click', function () { setMode(b.dataset.mode); });
  });

  function wrapSel(before, after, fallback) {
    var s = ta.selectionStart, e = ta.selectionEnd;
    var val = ta.value;
    var inner = val.slice(s, e) || fallback;
    ta.value = val.slice(0, s) + before + inner + after + val.slice(e);
    ta.focus();
    ta.selectionStart = s + before.length;
    ta.selectionEnd = s + before.length + inner.length;
    ta.dispatchEvent(new Event('input'));
  }

  document.querySelectorAll('.edtool').forEach(function (b) {
    b.addEventListener('click', function () {
      var act = b.dataset.act;
      if (act === 'bold') wrapSel('**', '**', 'bold');
      else if (act === 'italic') wrapSel('*', '*', 'italic');
      else if (act === 'h2') wrapSel('\n## ', '\n', 'Heading');
      else if (act === 'code') wrapSel('`', '`', 'code');
      else if (act === 'list') wrapSel('\n- ', '', 'item');
      else if (act === 'link') {
        var s = ta.selectionStart, e = ta.selectionEnd;
        var val = ta.value;
        var sel = val.slice(s, e);
        ta.value = val.slice(0, s) + '[[' + sel + val.slice(e);
        ta.focus();
        ta.selectionStart = ta.selectionEnd = s + 2 + sel.length;
        updateAc();
      }
    });
  });

  // ---------- [[ autocomplete ----------
  var acItems = [];
  var acIdx = 0;
  var acStart = -1;

  function insideCodeAt(pos) {
    var before = ta.value.slice(0, pos);
    var fences = (before.match(/```/g) || []).length;
    if (fences % 2 === 1) return true;
    var lineStart = before.lastIndexOf('\n') + 1;
    var line = before.slice(lineStart);
    return ((line.match(/`/g) || []).length % 2) === 1;
  }

  function formatInsertion(r) {
    var sameNs = r.ns === meta.ns;
    if (sameNs) return r.name;
    var list = byName[r.name] || [];
    var hasSame = list.some(function (x) { return x.ns === meta.ns; });
    if (r.ns === 'shared' && !hasSame) return r.name;
    if (list.length === 1) return r.name;
    return r.ns + '/' + r.name;
  }

  function hideAc() {
    acBox.hidden = true;
    acBox.textContent = '';
    acItems = [];
    acIdx = 0;
    acStart = -1;
  }

  function chooseAc(idx) {
    var r = acItems[idx];
    if (!r || acStart < 0) return;
    var pos = ta.selectionStart;
    var after = ta.value.slice(pos);
    var tail = after.slice(0, 2) === ']]' ? '' : ']]';
    var insert = '[[' + formatInsertion(r) + tail;
    ta.value = ta.value.slice(0, acStart) + insert + after;
    var caret = acStart + insert.length;
    ta.selectionStart = ta.selectionEnd = caret;
    hideAc();
    ta.focus();
    if (!wrap.classList.contains('mode-edit')) updatePreview();
  }

  function renderAc() {
    acBox.textContent = '';
    if (!acItems.length) {
      var empty = document.createElement('div');
      empty.className = 'acempty';
      empty.textContent = i18n.noMatch || 'No matching records';
      acBox.appendChild(empty);
      acBox.hidden = false;
      return;
    }
    acItems.forEach(function (r, idx) {
      var row = document.createElement('div');
      row.className = 'acitem' + (idx === acIdx ? ' active' : '');
      row.setAttribute('role', 'option');
      var nm = document.createElement('span');
      nm.className = 'acname';
      nm.textContent = r.ns + '/' + r.name;
      var ds = document.createElement('span');
      ds.className = 'acdesc';
      ds.textContent = r.desc || '';
      row.appendChild(nm);
      row.appendChild(ds);
      row.addEventListener('mousedown', function (ev) {
        ev.preventDefault();
        chooseAc(idx);
      });
      acBox.appendChild(row);
    });
    acBox.hidden = false;
  }

  function updateAc() {
    var pos = ta.selectionStart;
    if (pos !== ta.selectionEnd || insideCodeAt(pos)) { hideAc(); return; }
    var before = ta.value.slice(0, pos);
    var m = before.match(/\[\[([^\[\]\n|]*)$/);
    if (!m) { hideAc(); return; }
    acStart = pos - m[0].length;
    var needle = m[1].trim().toLowerCase();
    acItems = (meta.records || []).filter(function (r) {
      if (!needle) return true;
      var full = (r.ns + '/' + r.name).toLowerCase();
      return full.indexOf(needle) >= 0 || (r.desc || '').toLowerCase().indexOf(needle) >= 0;
    }).slice(0, 12);
    acIdx = 0;
    renderAc();
  }

  ta.addEventListener('input', function () {
    if (!wrap.classList.contains('mode-edit')) updatePreview();
    updateAc();
  });
  ta.addEventListener('click', updateAc);
  ta.addEventListener('blur', function () { setTimeout(hideAc, 120); });
  ta.addEventListener('keydown', function (ev) {
    if (acBox.hidden || !acItems.length) {
      if (ev.key === 'Escape' && !acBox.hidden) hideAc();
      return;
    }
    if (ev.key === 'ArrowDown') {
      ev.preventDefault();
      acIdx = (acIdx + 1) % acItems.length;
      renderAc();
    } else if (ev.key === 'ArrowUp') {
      ev.preventDefault();
      acIdx = (acIdx - 1 + acItems.length) % acItems.length;
      renderAc();
    } else if (ev.key === 'Enter' || ev.key === 'Tab') {
      ev.preventDefault();
      chooseAc(acIdx);
    } else if (ev.key === 'Escape') {
      ev.preventDefault();
      hideAc();
    }
  });

  // ---------- history preview & restore ----------
  var dlg = document.getElementById('ver-dialog');
  var dlgTitle = document.getElementById('ver-title');
  var dlgMeta = document.getElementById('ver-meta');
  var dlgContent = document.getElementById('ver-content');
  var dlgRestore = document.getElementById('ver-restore-btn');
  var dlgClose = document.getElementById('ver-close-btn');
  var activeVer = null;
  var shown = null;

  // Lines are added as text, never as HTML: a record can hold anything
  function showVersion(mode) {
    document.querySelectorAll('#ver-modes button').forEach(function (b) {
      b.classList.toggle('active', b.dataset.show === mode);
      b.setAttribute('aria-pressed', String(b.dataset.show === mode));
    });
    dlgContent.scrollTop = 0;
    if (mode === 'content') { dlgContent.textContent = shown.content || ''; return; }
    dlgContent.textContent = shown[mode].length ? '' : (i18n.noDiff || 'The text is the same.');
    shown[mode].forEach(function (line) {
      var el = document.createElement('span');
      el.className = 'dl' + (line[0] === '+' ? ' add' : line[0] === '-' ? ' del' : '');
      el.textContent = line[0] + ' ' + line[1];
      dlgContent.appendChild(el);
    });
  }

  function readError(res, fallback) {
    return res.json().catch(function () { return {}; }).then(function (d) {
      return (d && d.error) ? d.error : fallback;
    });
  }

  function doRestore(ver) {
    var msg = (i18n.confirmRestore || 'Restore version #{n}? Current content will stay in history.').replace('{n}', String(ver));
    if (!window.confirm(msg)) return;
    fetch('/api/memory/restore', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': meta.csrf,
      },
      body: JSON.stringify({ ns: meta.ns, name: meta.name, version: Number(ver) }),
    }).then(function (res) {
      if (!res.ok) {
        return readError(res, i18n.restoreFail || 'Failed to restore version.').then(function (err) {
          throw new Error(err);
        });
      }
      window.location.href = '/memory?ns=' + encodeURIComponent(meta.ns) + '&name=' + encodeURIComponent(meta.name) + '&saved=1';
    }).catch(function (err) {
      window.alert((err && err.message) || i18n.restoreFail || 'Failed to restore version.');
    });
  }

  document.addEventListener('click', function (ev) {
    var pv = ev.target.closest('.ver-preview');
    if (pv && dlg) {
      var ver = Number(pv.dataset.version);
      activeVer = ver;
      fetch('/api/memory/version?ns=' + encodeURIComponent(meta.ns) + '&name=' + encodeURIComponent(meta.name) + '&version=' + ver)
        .then(function (res) {
          if (!res.ok) {
            return readError(res, i18n.loadFail || 'Failed to load version.').then(function (err) {
              throw new Error(err);
            });
          }
          return res.json();
        })
        .then(function (d) {
          dlgTitle.textContent = (i18n.version || 'Version') + ' #' + d.version + ' — ' + (d.action || '');
          var changed = (d.changed || []).join(', ');
          var delta = (d.chars >= 0 ? '+' : '') + String(d.chars || 0);
          dlgMeta.textContent = (d.agent || '') + ' · ' + (d.ts || '') +
            (changed ? ' · ' + (i18n.changes || 'Changes') + ': ' + changed + ' (' + delta + ')' : '');
          shown = d;
          showVersion('content');
          if (dlgRestore) {
            dlgRestore.hidden = pv.dataset.latest === '1';
          }
          if (typeof dlg.showModal === 'function') dlg.showModal();
          else dlg.setAttribute('open', '');
        })
        .catch(function (err) {
          window.alert((err && err.message) || i18n.loadFail || 'Failed to load version.');
        });
      return;
    }
    var mode = ev.target.closest('#ver-modes button');
    if (mode && shown) { showVersion(mode.dataset.show); return; }
    var rb = ev.target.closest('.ver-restore');
    if (rb) {
      doRestore(Number(rb.dataset.version));
    }
  });
  if (dlgRestore) {
    dlgRestore.addEventListener('click', function () {
      if (activeVer !== null) doRestore(activeVer);
    });
  }
  if (dlgClose && dlg) {
    dlgClose.addEventListener('click', function () {
      if (typeof dlg.close === 'function') dlg.close();
      else dlg.removeAttribute('open');
    });
  }
})();
</script>"""


async def memory_view(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    ns = request.query_params.get("ns", "")
    name = request.query_params.get("name", "")
    try:
        m = STORE.read(ns, name)
        hist = STORE.history(ns, name)
        backs = STORE.backlinks(ns, name)
    except Exception as e:
        return _err(str(e), "/memories")

    saved = request.query_params.get("saved") == "1"
    note = f"<p class=ok>{esc(t('Saved.'))}</p>" if saved else ""

    indexed_hist = []
    ver_counter = 0
    for h in hist:
        if h.get("content") is not None:
            indexed_hist.append((ver_counter, h))
            ver_counter += 1
        else:
            indexed_hist.append((None, h))
    latest_ver = ver_counter - 1

    hrows = []
    for ver_idx, h in reversed(indexed_hist):
        if ver_idx is None:
            actions = ""
        else:
            is_latest = "1" if ver_idx == latest_ver else "0"
            actions = (
                f"<button type=button class='ghost ver-preview'"
                f" data-version='{ver_idx}' data-latest='{is_latest}'>"
                f"{esc(t('Preview'))}</button>"
            )
            if ver_idx < latest_ver:
                actions += (
                    f"<button type=button class='ghost ver-restore'"
                    f" data-version='{ver_idx}'>{esc(t('Restore'))}</button>"
                )
        hrows.append(
            f"<tr><td>{esc(local_time(h['ts']))}</td><td>{esc(h['action'])}</td>"
            f"<td>{esc(h['agent'])}</td><td class=muted>{esc(h.get('note', ''))}</td>"
            f"<td style='white-space:nowrap'>{actions}</td></tr>"
        )
    hrows_html = "".join(hrows)

    if backs:
        bl_items = "".join(
            f"<li><a href='/memory?ns={quote_plus(b['namespace'])}&name={quote_plus(b['name'])}'>"
            f"<span class=muted>{esc(b['namespace'])}/</span>{esc(b['name'])}</a>"
            + (f" <span class=muted>— {esc(b['description'])}</span>" if b.get("description") else "")
            + "</li>"
            for b in backs)
        backlinks_html = f"<ul class=backlinks>{bl_items}</ul>"
    else:
        backlinks_html = f"<p class=muted>{esc(t('No other records link here yet.'))}</p>"

    all_recs = STORE.list()
    meta_json = json.dumps({
        "ns": m["namespace"],
        "name": m["name"],
        "csrf": csrf(request),
        "records": [
            {"ns": r["namespace"], "name": r["name"], "desc": (r.get("description") or "")[:120]}
            for r in all_recs
        ],
        "placeholders": sorted(links.LINK_PLACEHOLDERS),
        "i18n": {
            "brokenLink": t("Broken link: target record does not exist"),
            "noMatch": t("No matching records"),
            "confirmRestore": t("Restore version #{n}? Current content will stay in history."),
            "version": t("Version"),
            "changes": t("Changes"),
            "noDiff": t("The text is the same."),
            "loadFail": t("Failed to load version."),
            "restoreFail": t("Failed to restore version."),
        },
    }, ensure_ascii=False).replace("<", "\\u003c")

    known = STORE.known_tags()
    current = m.get("tags") or []
    # the known tags are offered as a datalist, but the field stays free text: the
    # user is the authority on the taxonomy, so the approval rule that binds agents
    # must not block them here
    datalist = "".join(f"<option value='{esc(tg)}'>" for tg in known)

    share = m.get("share")
    agents = [a["name"] for a in STORE.list_agents()]
    boxes = "".join(
        f"<label class=agentbox><input type=checkbox name=share value='{esc(a)}'"
        f"{' checked' if share is not None and a in share else ''}> {esc(a)}</label>"
        for a in agents) or f"<span class=muted>{esc(t('(no agents yet)'))}</span>"

    inherit = share is None
    body = f"""
{note}
<h2>{esc(ns)}/{esc(name)}</h2>
<p class=muted>{esc(t('author'))} <strong>{esc(m['author'])}</strong>, {esc(t('last'))}
{esc(m['updated_by'])} {esc(t('at'))} {esc(local_time(m['updated']))} ·
{esc(t('created'))} {esc(local_time(m.get('created') or ''))}</p>

<form method=post action="/memory/save">
{csrf_field(request)}
<input type=hidden name=ns value="{esc(ns)}"><input type=hidden name=name value="{esc(name)}">

<p><label>{esc(t('description'))}<br>
<input name=description value="{esc(m['description'])}" style="width:100%"></label></p>

<p><label>{esc(t('type'))}
<input name=type value="{esc(m['type'])}" size=16></label>
&nbsp;&nbsp;<label>{esc(t('tags'))} <small>{esc(t('(comma separated)'))}</small><br>
<input name=tags list=knowntags value="{esc(', '.join(current))}" style="width:100%"></label>
<datalist id=knowntags>{datalist}</datalist></p>

<fieldset class=card>
<legend>{esc(t('Who may see this record'))}</legend>
<p><label><input type=radio name=mode value=inherit{' checked' if inherit else ''}>
{esc(t('Anyone allowed by the namespace permissions (default)'))}</label></p>
<p><label><input type=radio name=mode value=restrict{'' if inherit else ' checked'}>
{esc(t('Only the agents ticked below'))}</label></p>
<p class=agentlist>{boxes}</p>
<p class=muted>{esc(t('This narrows the namespace permissions, it never widens them. '
                      'Only you can change it — no agent can grant itself access.'))}</p>
</fieldset>

<div><label for=mem-content>{esc(t('content'))} <small>{esc(t('(markdown)'))}</small></label>
<div class=edbar>
  <div class=edgroup>
    <button type=button class='ghost edtool' data-act=bold title='Bold'><strong>B</strong></button>
    <button type=button class='ghost edtool' data-act=italic title='Italic'><em>I</em></button>
    <button type=button class='ghost edtool' data-act=h2 title='Heading 2'>H2</button>
    <button type=button class='ghost edtool' data-act=code title='Code'>&lt;/&gt;</button>
    <button type=button class='ghost edtool' data-act=list title='List'>•</button>
    <button type=button class='ghost edtool' data-act=link title='{esc(t('Insert wiki-link'))}'>[[Link]]</button>
  </div>
  <div class=edgroup>
    <button type=button class='ghost edmode active' data-mode=edit>{esc(t('Edit'))}</button>
    <button type=button class='ghost edmode' data-mode=split>{esc(t('Split'))}</button>
    <button type=button class='ghost edmode' data-mode=preview>{esc(t('Preview'))}</button>
  </div>
</div>
<div class='edwrap mode-edit' id=edwrap>
  <div class=edpane>
    <textarea name=content id=mem-content class=editor rows=24>{esc(m['content'])}</textarea>
    <div id=wiki-ac class=acbox hidden role=listbox></div>
  </div>
  <div id=mem-preview class=mdpreview aria-live=polite></div>
</div></div>

<p><button type=submit>{esc(t('Save changes'))}</button>
&nbsp;<a href="/memories?ns={quote_plus(ns)}">{esc(t('back'))}</a></p>
</form>

{_attachments_panel(request, ns, name)}

<section class=card id=local-graph-card>
<div class=cardhead>
  <h3>{esc(t('Local graph'))}</h3>
  <div class=cardhead-tools>
    <span class=muted>{esc(t('Depth'))}:</span>
    <button type=button class='ghost lg-depth active' data-depth=1>1</button>
    <button type=button class='ghost lg-depth' data-depth=2>2</button>
    <button type=button class=ghost id=lg-reset>{esc(t('Reset view'))}</button>
    &nbsp;<a href="/graph?{_qs(focus_ns=m['namespace'], focus_name=m['name'], depth='2')}">{esc(t('Open full graph'))} →</a>
  </div>
</div>
<div class='graphbox graphbox-local' id=local-graph>
  <canvas></canvas>
  <div class=graphtip hidden></div>
  <div class=graphempty hidden></div>
</div>
</section>

<section class=card id=backlinks>
<h3>{esc(t('Backlinks'))} ({len(backs)})</h3>
{backlinks_html}
</section>

<h3>{esc(t('History'))} ({len(hist)})</h3>
<table><tr><th>{esc(t('when'))}</th><th>{esc(t('action'))}</th><th>{esc(t('who'))}</th><th>{esc(t('why'))}</th><th>{esc(t('Actions'))}</th></tr>{hrows_html}</table>

<dialog id=ver-dialog>
  <h3 id=ver-title></h3>
  <p class=muted id=ver-meta></p>
  <div class=edgroup id=ver-modes>
    <button type=button class='ghost' data-show=content>{esc(t('Text'))}</button>
    <button type=button class='ghost' data-show=before>{esc(t('What this version changed'))}</button>
    <button type=button class='ghost' data-show=since>{esc(t('What has changed since'))}</button>
  </div>
  <pre id=ver-content></pre>
  <div class=actions>
    <button type=button class=primary id=ver-restore-btn>{esc(t('Restore this version'))}</button>
    <button type=button id=ver-close-btn>{esc(t('Close'))}</button>
  </div>
</dialog>
<script type="application/json" id="mem-meta">{meta_json}</script>
{MEMORY_EDITOR_JS}
<script src="/assets/graph.js"></script>
<script>
(function () {{
  var box = document.getElementById('local-graph');
  var metaEl = document.getElementById('mem-meta');
  if (!box || !metaEl || !window.AilurusGraph) return;
  var meta = JSON.parse(metaEl.textContent);
  var base = '/api/graph?focus_ns=' + encodeURIComponent(meta.ns) +
             '&focus_name=' + encodeURIComponent(meta.name);
  var g = window.AilurusGraph.mount(box, {{
    url: base + '&depth=1',
    focusId: meta.ns + '/' + meta.name,
    i18n: {{
      noNeighborsText: {json.dumps(t('No linked neighbors yet.'), ensure_ascii=False)},
      loadFail: {json.dumps(t('Failed to load graph.'), ensure_ascii=False)}
    }}
  }});
  document.querySelectorAll('.lg-depth').forEach(function (btn) {{
    btn.addEventListener('click', function () {{
      var d = btn.dataset.depth;
      document.querySelectorAll('.lg-depth').forEach(function (b) {{
        b.classList.toggle('active', b === btn);
      }});
      g.load(base + '&depth=' + encodeURIComponent(d), meta.ns + '/' + meta.name);
    }});
  }});
  var reset = document.getElementById('lg-reset');
  if (reset) reset.addEventListener('click', function () {{ g.fitView(); }});
}})();
</script>
"""
    return layout(f"{ns}/{name}", body)


async def memory_save(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/memories")
    ns, name = form.get("ns", ""), form.get("name", "")
    tags = [x.strip() for x in form.get("tags", "").split(",") if x.strip()]
    mode = form.get("mode", "inherit")
    share = None if mode == "inherit" else form.getlist("share")
    content = form.get("content")
    content = None if content is None else lf(content)
    new = {"description": form.get("description"), "type": form.get("type") or None,
           "tags": tags, "content": content}
    old = {**(STORE.peek(ns, name) or {}), **(STORE.text(ns, name) or {})}
    if old and old["share"] == share and all(v is None or v == old[k] for k, v in new.items()):
        # saved without a change: no new version, and `verified` still holds
        return RedirectResponse(f"/memory?{_qs(ns=ns, name=name)}&saved=1", 303)
    try:
        # _trusted: this is the user, so the tag-approval rule and the share guard
        # that apply to agents do not apply here
        STORE.update(namespace=ns, name=name, agent="user", _trusted=True,
                     share=share, _set_share=True, **new)
    except Exception as e:
        return _err(str(e), "/memories")
    return RedirectResponse(f"/memory?{_qs(ns=ns, name=name)}&saved=1", 303)



def _updates_section(request: Request) -> str:
    cfg = updates.config(STORE)
    hint = t("Off by default: with it on, this server asks GitHub once a day which "
             "version is the latest -- the only connection Ailurus Memory ever opens to "
             "the outside. Nothing is downloaded or installed; you are only told.")
    agents_hint = t("The agents then mention a new version once per session, so you hear "
                    "about it from the AI you are already talking to.")
    if cfg.get("last_error"):
        status = (f"<p class=danger>{esc(t('The last check failed'))}"
                  f" ({esc(local_time(cfg.get('last_check') or ''))}): {esc(cfg['last_error'])}</p>")
    elif cfg.get("last_check"):
        latest = cfg.get("latest") or "?"
        state = (t("a newer version is available") if updates.newer(cfg.get("latest"))
                 else t("you are up to date"))
        status = (f"<p class=muted>{esc(t('Last check'))}: {esc(local_time(cfg['last_check']))}"
                  f" — {esc(t('latest release'))} {esc(latest)}, {esc(t('this one runs'))} "
                  f"{esc(__version__)}: {esc(state)}.</p>")
    else:
        status = f"<p class=muted>{esc(t('Never checked.'))}</p>"
    return (
        f"<h3 id=updates>{esc(t('Update check'))}</h3>"
        f"<p class=muted>{esc(hint)}</p>{status}"
        f"<form method=post action='/settings/updates'>{csrf_field(request)}"
        f"<p><label><input type=checkbox name=enabled value=1"
        f"{' checked' if cfg['enabled'] else ''}> {esc(t('Check for new versions'))}</label><br>"
        f"<label><input type=checkbox name=tell_agents value=1"
        f"{' checked' if cfg['tell_agents'] else ''}> "
        f"{esc(t('Tell the AI agents too (added to their instructions)'))}</label><br>"
        f"<span class=muted>{esc(agents_hint)}</span></p>"
        f"<button type=submit>{esc(t('Save'))}</button></form>"
        + (f"<form method=post action='/settings/updates/check' class=inline>{csrf_field(request)}"
           f"<button type=submit>{esc(t('Check now'))}</button></form>" if cfg["enabled"] else ""))


async def save_updates(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    enabled = bool(form.get("enabled"))
    updates.save(STORE, enabled=enabled, tell_agents=bool(form.get("tell_agents")))
    if enabled and updates.due(updates.config(STORE)):
        await run_in_threadpool(updates.check_now, STORE)
    return RedirectResponse("/settings#updates", 303)


async def check_updates(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    if updates.config(STORE)["enabled"]:
        await run_in_threadpool(updates.check_now, STORE)
    return RedirectResponse("/settings#updates", 303)


def _upkeep_section(request: Request) -> str:
    on = upkeep.enabled(STORE)
    hint = t("Off by default. With it on, the AI agents keep the memory in order as they "
             "work: a record they read comes with the problems found in it. Safe ones "
             "(broken links, missing tags or descriptions, missing headings) they fix on "
             "their own; questions only you can answer they raise only when you bring the "
             "subject up yourself.")
    link = (f" <a href='/upkeep'>{esc(t('What the agents see and did'))} →</a>" if on else "")
    return (
        f"<h3 id=upkeep>{esc(t('Memory upkeep by the agents'))}</h3>"
        f"<p class=muted>{esc(hint)}{link}</p>"
        f"<form method=post action='/settings/upkeep'>{csrf_field(request)}"
        f"<p><label><input type=checkbox name=enabled value=1{' checked' if on else ''}> "
        f"{esc(t('Let the agents keep this memory in order'))}</label></p>"
        f"<button type=submit>{esc(t('Save'))}</button></form>")


async def save_upkeep(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    upkeep.set_enabled(STORE, bool(form.get("enabled")))
    return RedirectResponse("/settings#upkeep", 303)


FIX_LABELS = {"safe": "agents fix it", "ask_user": "asks you, on topic",
              "note": "kept in mind"}
OUTCOME_LABELS = {"fixed": "fixed", "not_a_problem": "not a problem",
                  "user_said_keep": "you said keep"}


def _record_links(records: list[str]) -> str:
    out = []
    for rec in records:
        ns, name = rec.split("/", 1)
        out.append(f"<a href='/memory?ns={quote_plus(ns)}&name={quote_plus(name)}'>"
                   f"{esc(rec)}</a>")
    return " ↔ ".join(out)


def _pick(value: str, label: str) -> str:
    return (f"<input type=checkbox name=id value='{esc(value)}'"
            f" aria-label='{esc(label)}'>")


def _pick_all() -> str:
    return f"<input type=checkbox class=pickall aria-label='{esc(t('Tick all'))}'>"


PICK_JS = """<script>
document.addEventListener('change', function (e) {
  if (!e.target.classList.contains('pickall')) return;
  e.target.closest('table').querySelectorAll('input[name=id]').forEach(function (b) {
    b.checked = e.target.checked;
  });
});
</script>"""


def _overrule_form(request: Request, fid: str, action: str, label: str) -> str:
    return (f"<form method=post action='/upkeep/overrule' class=inline>{csrf_field(request)}"
            f"<input type=hidden name=id value='{esc(fid)}'>"
            f"<input type=hidden name=action value='{esc(action)}'>"
            f"<button type=submit class=ghost>{esc(t(label))}</button></form>")


async def upkeep_page(request: Request):
    """What the agents are told and what they did. Read-only apart from overruling:
    the owner does not work through this list -- the agents do (David, 2026-11-17)."""
    if not authed(request):
        return RedirectResponse("/login", 303)
    found, _ = await run_in_threadpool(upkeep.open_findings, STORE)
    rows, similar = [], []
    # an overlap is found once from each side; it is one problem
    found = list({f["id"]: f for f in found}.values())
    for f in sorted(found, key=lambda f: (("safe", "ask_user", "note").index(f["fix"]),
                                          -f.get("score", 0), f["records"])):
        if f["check"] == "overlap":
            similar.append(f"<tr><td>{_pick(f['id'], ' ↔ '.join(f['records']))}</td>"
                           f"<td>{_record_links(f['records'])}</td>"
                           f"<td>{f['score']:.2f}</td>"
                           "</tr>")
            continue
        rows.append(f"<tr><td>{_record_links(f['records'])}</td>"
                    f"<td>{esc(f['check'])}</td><td>{esc(f['detail'])}</td>"
                    f"<td>{esc(t(FIX_LABELS[f['fix']]))}</td>"
                    f"<td>{_overrule_form(request, f['id'], 'keep', 'Leave it')}</td></tr>")
    open_tbl = (f"<table><thead><tr><th>{esc(t('record'))}</th><th>{esc(t('check'))}</th>"
                f"<th>{esc(t('what is wrong'))}</th><th>{esc(t('who acts'))}</th><th></th>"
                f"</tr></thead><tbody>{''.join(rows)}</tbody></table>" if rows
                else "" if similar else f"<p class=ok>{esc(t('Nothing open.'))}</p>")
    if similar:
        summary = t("Similar records that may be one subject ({n})").format(n=len(similar))
        open_tbl += (f"<details><summary>{esc(summary)}</summary>"
                     f"<form method=post action='/upkeep/overrule'>{csrf_field(request)}"
                     f"<input type=hidden name=action value=keep><table><thead><tr>"
                     f"<th>{_pick_all()}</th>"
                     f"<th>{esc(t('record'))}</th><th>{esc(t('similarity'))}</th>"
                     f"</tr></thead><tbody>{''.join(similar)}</tbody></table>"
                     f"<p><button>{esc(t('Leave the ticked ones'))}</button></p></form>"
                     f"</details>{PICK_JS}")
    decided = sorted(upkeep.decisions(STORE).items(), key=lambda kv: kv[1].get("at", ""),
                     reverse=True)
    drows = []
    for fid, d in decided[:200]:
        drows.append(f"<tr><td>{esc(local_time(d.get('at', '')))}</td>"
                     f"<td>{esc(d.get('by', ''))}</td>"
                     f"<td>{esc(t(OUTCOME_LABELS.get(d.get('outcome'), d.get('outcome', ''))))}</td>"
                     f"<td>{_record_links(d.get('records', []))}</td>"
                     f"<td>{esc(d.get('detail', ''))}</td>"
                     f"<td>{_overrule_form(request, fid, 'reopen', 'Reopen')}</td></tr>")
    done_tbl = (f"<table><thead><tr><th>{esc(t('when'))}</th><th>{esc(t('who'))}</th>"
                f"<th>{esc(t('decision'))}</th><th>{esc(t('record'))}</th>"
                f"<th>{esc(t('what it was'))}</th><th></th></tr></thead>"
                f"<tbody>{''.join(drows)}</tbody></table>" if drows
                else f"<p class=muted>{esc(t('No decisions yet.'))}</p>")
    off = ("" if upkeep.enabled(STORE) else
           f"<p class=warn>{esc(t('Upkeep is off: agents do not see any of this.'))} "
           f"<a href='/settings#upkeep'>{esc(t('Settings'))}</a></p>")
    intro = t("You do not need to work through this -- the agents do. "
              "You can only overrule them.")
    body = (f"<h2>{esc(t('Memory upkeep'))}</h2>{off}"
            f"<p class=muted>{esc(intro)}</p>"
            f"<h3>{esc(t('Open'))}</h3>{open_tbl}"
            f"<h3>{esc(t('Decided'))}</h3>{done_tbl}")
    return layout(t("Memory upkeep"), body)


async def upkeep_overrule(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/upkeep")
    action = form.get("action", "")
    if action in ("reopen", "keep"):
        await run_in_threadpool(upkeep.overrule, STORE,
                                [str(x) for x in form.getlist("id")], action)
    return RedirectResponse("/upkeep", 303)


# ---------- reminders (1.7.0) ----------
def _reminders_section(request: Request) -> str:
    cfg = reminders.config(STORE)
    on = bool(cfg["enabled"])
    hint = t("Off by default. With it on, the AI agents can leave reminders in this "
             "memory, with a date or about a record. A due one is shown to every agent "
             "when it connects; one about a record comes up when that record is read. "
             "Leave it off in a memory whose content may be read aloud.")
    link = (f" <a href='/reminders'>{esc(t('Open and archived reminders'))} →</a>"
            if on else "")
    return (
        f"<h3 id=reminders>{esc(t('Reminders'))}</h3>"
        f"<p class=muted>{esc(hint)}{link}</p>"
        f"<form method=post action='/settings/reminders'>{csrf_field(request)}"
        f"<p><label><input type=checkbox name=enabled value=1{' checked' if on else ''}> "
        f"{esc(t('Let the agents use reminders in this memory'))}</label></p>"
        f"<p>{esc(t('Keep finished reminders for (days)'))} "
        f"<input name=retention_days type=number min=0 max=3650 size=5"
        f" value='{esc(cfg['retention_days'])}'><br>"
        f"<span class=muted>{esc(t('After that a finished reminder is removed for good, '
                                   'its history included. 0 keeps them for ever.'))}"
        f"</span></p>"
        f"<p>{esc(t('Time zone'))} "
        f"<input name=timezone size=28 value='{esc(clock.config(STORE)['timezone'])}'"
        f" placeholder='Europe/Prague'><br>"
        f"<span class=muted>{esc(t('Decides when a date becomes due and how the timeline '
                                   'splits days. Empty uses the time zone of the machine '
                                   'this runs on, which is UTC in Docker.'))} "
        f"{esc(t('The server thinks it is'))} {esc(clock.label(clock.now(STORE)))}.</span></p>"
        f"<button type=submit>{esc(t('Save'))}</button></form>")


async def save_reminders(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    try:
        clock.save(STORE, str(form.get("timezone", "")))
        reminders.save_config(STORE, enabled=bool(form.get("enabled")),
                              retention_days=int(form.get("retention_days") or 0))
    except ValueError as e:
        return _err(str(e), "/settings#reminders")
    return RedirectResponse("/settings#reminders", 303)


def _reminder_form(request: Request, m: dict, action: str, label: str) -> str:
    return (f"<form method=post action='/reminders/act' class=inline>{csrf_field(request)}"
            f"<input type=hidden name=ns value='{esc(m['namespace'])}'>"
            f"<input type=hidden name=name value='{esc(m['name'])}'>"
            f"<input type=hidden name=action value='{esc(action)}'>"
            f"<button type=submit class=ghost>{esc(t(label))}</button></form>")


def _reminder_about(m: dict) -> str:
    refs = (m.get("reminder") or {}).get("about") or []
    return _record_links(refs).replace(" ↔ ", ", ") if refs else ""


async def reminders_page(request: Request):
    """Open reminders and the archive of finished ones. The agents create and finish
    them; this page is for looking, and for clearing one out by hand."""
    if not authed(request):
        return RedirectResponse("/login", 303)
    ov = await run_in_threadpool(reminders.overview, STORE)

    def link(m):
        return (f"<a href='/memory?ns={quote_plus(m['namespace'])}"
                f"&name={quote_plus(m['name'])}'>{esc(m['namespace'])}/{esc(m['name'])}</a>")

    rows = []
    for m in ov["open"]:
        r = m.get("reminder") or {}
        rows.append(f"<tr><td>{esc((r.get('due') or '')[:16].replace('T', ' '))}</td>"
                    f"<td>{link(m)}</td><td>{esc(m.get('description', ''))}</td>"
                    f"<td>{_reminder_about(m)}</td><td>{esc(m.get('author', ''))}</td>"
                    f"<td>{_reminder_form(request, m, 'done', 'Mark done')}</td></tr>")
    open_tbl = (f"<table><thead><tr><th>{esc(t('due'))}</th><th>{esc(t('record'))}</th>"
                f"<th>{esc(t('what to say'))}</th><th>{esc(t('about'))}</th>"
                f"<th>{esc(t('who'))}</th><th></th></tr></thead>"
                f"<tbody>{''.join(rows)}</tbody></table>" if rows
                else f"<p class=ok>{esc(t('Nothing open.'))}</p>")
    drows = []
    for m in ov["done"][:500]:
        r = m.get("reminder") or {}
        drows.append(f"<tr><td>{esc(local_time(r.get('done_at', '')))}</td>"
                     f"<td>{esc(r.get('done_by', ''))}</td><td>{link(m)}</td>"
                     f"<td>{esc(m.get('description', ''))}</td>"
                     f"<td>{_reminder_form(request, m, 'reopen', 'Reopen')}"
                     f"{_reminder_form(request, m, 'delete', 'Delete')}</td></tr>")
    done_tbl = (f"<table><thead><tr><th>{esc(t('finished'))}</th><th>{esc(t('who'))}</th>"
                f"<th>{esc(t('record'))}</th><th>{esc(t('what to say'))}</th><th></th>"
                f"</tr></thead><tbody>{''.join(drows)}</tbody></table>" if drows
                else f"<p class=muted>{esc(t('The archive is empty.'))}</p>")
    cfg = reminders.config(STORE)
    off = ("" if cfg["enabled"] else
           f"<p class=warn>{esc(t('Reminders are off: agents cannot create them and none is delivered.'))} "
           f"<a href='/settings#reminders'>{esc(t('Settings'))}</a></p>")
    days = int(cfg.get("retention_days") or 0)
    keep = (t("Finished reminders are kept for {days} days, then removed for good.").format(days=days)
            if days else t("Finished reminders are kept for ever."))
    clock_line = (f"<p class=muted>{esc(t('The server thinks it is'))} "
                  f"{esc(clock.label(clock.now(STORE)))}. "
                  f"{esc(t('A reminder is not an alarm: it comes up the next time an agent uses the memory.'))}</p>")
    body = (f"<h2>{esc(t('Reminders'))}</h2>{off}{clock_line}"
            f"<h3>{esc(t('Open'))}</h3>{open_tbl}"
            f"<h3>{esc(t('Archive'))}</h3><p class=muted>{esc(keep)}</p>{done_tbl}")
    return layout(t("Reminders"), body, wide=True)


async def reminders_act(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/reminders")
    ns, name = str(form.get("ns", "")), str(form.get("name", ""))
    action = form.get("action", "")
    try:
        if action in ("done", "reopen"):
            current = STORE.read(ns, name)
            rem = reminders.build(current.get("reminder"), namespace=ns, agent="owner",
                                  done=(action == "done"))
            STORE.update(namespace=ns, name=name, agent="owner", reminder=rem,
                         _trusted=True, note=f"{action} from the admin web")
        elif action == "delete":
            # purge removes the history too; this page must only ever do that to a
            # reminder, whatever namespace and name a request names
            if STORE.read(ns, name).get("type") != reminders.TYPE:
                raise ValueError(f"{ns}/{name} is not a reminder")
            STORE.purge(ns, name, agent="owner", only_type=reminders.TYPE)
    except (FileNotFoundError, ValueError) as e:
        return _err(str(e), "/reminders")
    return RedirectResponse("/reminders", 303)


def _upkeep_line() -> str:
    """One line on the overview, only while upkeep is on."""
    if not upkeep.enabled(STORE):
        return ""
    try:
        sm = upkeep.summary(STORE)
    except Exception:
        return ""
    text = t("Upkeep: {open} open ({ask} waiting for you to bring the subject up), "
             "{fixed} fixed by agents in the last {days} days").format(
        open=sm["open"], ask=sm["by_fix"]["ask_user"], fixed=sm["fixed_recently"],
        days=sm["days"])
    return f"<p class=muted><a href='/upkeep'>{esc(text)}</a></p>"


async def settings_page(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    return _settings_response(request)


def _settings_response(request: Request, modal: str = "") -> HTMLResponse:
    cfg = export.config(STORE)
    remembered = keystore.is_remembered()
    can_remember, backend = keystore.available()

    status = ""
    if cfg.get("last_error"):
        status = f"<p class=danger>{esc(t('Last export failed'))}: {esc(t(cfg['last_error']))}</p>"
    elif cfg.get("last_run"):
        status = (f"<p class=ok>{esc(t('Last export'))}: {esc(local_time(cfg['last_run'], seconds=True))}"
                  f" &mdash; {esc(cfg.get('last_detail', ''))}</p>")
    else:
        status = f"<p class=muted>{esc(t('Nothing exported yet.'))}</p>"

    export_hint = t(
        "The export is the ENCRYPTED database, exactly as it sits on disk -- not a "
        "readable dump. It carries no passphrase, so it is safe to write to a network "
        "share or ship offsite; without the passphrase it cannot be read. Point the "
        "folder at a share and your existing backup handles the rest.")
    catchup_hint = t(
        "An overdue export runs as soon as the application is next started, so a "
        "machine that was switched off does not simply skip a day.")

    body = (
        f"<h2>{esc(t('Settings'))}</h2>"
        f"{_restore_flash(request)}")
    groups = (("backup", t("Backup")), ("access", t("Access and security")),
              ("agents", t("What agents may do on their own")), ("app", t("Application")))
    body += ("<p class=jump>" + "".join(f"<a href='#{k}'>{esc(v)}</a>" for k, v in groups) + "</p>")
    heading = {k: f"<h2 class=group id={k}>{esc(v)}</h2>" for k, v in groups}

    backup_part = (
        f"<h3>{esc(t('Scheduled export'))}</h3>"
        f"<p class=muted>{esc(export_hint)}</p>"
        f"{status}"
        f"<form method=post action='/settings/export'>{csrf_field(request)}"
        f"<p><label><input type=checkbox name=enabled value=1"
        f"{' checked' if cfg.get('enabled') else ''}> {esc(t('Export automatically'))}</label><br>"
        f"<span class=muted>{esc(t('With this on, a copy is made whenever the memory '
                                   'changes — once the wait below has passed since the '
                                   'last one. Nothing changes, nothing is copied.'))}"
        f"</span></p>"
        f"<p>{esc(t('Destination folder'))}<br>"
        f"<input name=folder size=60 value='{esc(cfg.get('folder', ''))}'"
        f" placeholder='{esc(t('e.g. a mounted share'))}'></p>"
        f"<p>{esc(t('After a change, wait (minutes)'))} "
        f"<input name=on_change_minutes type=number min=1 max=1440 size=5"
        f" value='{esc(cfg.get('on_change_minutes', 15))}'>"
        f" &nbsp; {esc(t('Keep copies'))} "
        f"<input name=keep type=number min=1 max=999 size=5"
        f" value='{esc(cfg.get('keep', 14))}'><br>"
        f"<span class=muted>{esc(t('The wait is what stops a busy session from filling '
                                   'the whole retention with one copy per write.'))}"
        f"</span></p>"
        f"<p><label><input type=checkbox name=periodic value=1"
        f"{' checked' if cfg.get('periodic', True) else ''}> "
        f"{esc(t('Also copy on a schedule, even with nothing changed'))}</label> "
        f"{esc(t('Every (hours)'))} "
        f"<input name=interval_hours type=number min=1 max=8760 size=5"
        f" value='{esc(cfg.get('interval_hours', 24))}'><br>"
        f"<span class=muted>{esc(t('Recommended: it is the only copy that would still '
                                   'be made if change detection ever went wrong. Turn it '
                                   'off to stop identical copies accumulating on quiet '
                                   'days.'))}</span></p>"
        f"<p class=muted>{esc(catchup_hint)}</p>"
        f"<button type=submit>{esc(t('Save'))}</button></form>"

        f"<form method=post action='/settings/export/run' class=inline>{csrf_field(request)}"
        f"<button type=submit>{esc(t('Export now'))}</button></form>"
        f"<a href='/settings/export/download'><button type=button>"
        f"{esc(t('Download a copy'))}</button></a>"

        f"{_restore_section(request)}")
    access = (f"<h3>{esc(t('Master passphrase'))}</h3>"
              f"<p><a href='/passphrase'>{esc(t('Change master passphrase'))}</a></p>")

    if not can_remember:
        access += (f"<p class=muted>{esc(t('This machine has no credential store, so the '
                                        'passphrase cannot be remembered here.'))}"
                 f" ({esc(backend)})</p>")
    elif remembered:
        remembered_text = (
            t("The passphrase is remembered in the Keychain, and the application starts "
              "unattended.") if sys.platform == "darwin" else
            t("The passphrase is remembered in the OS credential store, and the "
              "application starts unattended."))
        access += (f"<p class=ok>{esc(remembered_text)}</p>"
                 f"<form method=post action='/settings/forget'>{csrf_field(request)}"
                 f"<button type=submit>{esc(t('Forget it and ask me again'))}</button></form>")
    else:
        warn = t("Remembering it means anything running as your user account can read "
                 "it back, so the encryption stops protecting THIS machine. It keeps "
                 "protecting every copy elsewhere -- the share, the offsite backup, a "
                 "stolen disk. Enter the passphrase to confirm.")
        access += (f"<p class=muted>{esc(warn)}</p>"
                 f"<form method=post action='/settings/remember'>{csrf_field(request)}"
                 f"<input type=password name=passphrase required"
                 f" placeholder='{esc(t('master passphrase'))}'>"
                 f"<button type=submit>{esc(t('Remember on this machine'))}</button></form>")

    access += _network_section(request) + _tls_section(request)
    body += (heading["backup"] + cards(backup_part) + heading["access"] + cards(access)
             + heading["agents"] + cards(_upkeep_section(request) + _reminders_section(request))
             + heading["app"] + cards(_updates_section(request) + _autostart_section(request)
                                      + _installation_section()))
    # Dialogs go OUTSIDE cards(): it splits the page on every <h3>, a dialog's included.
    # The upload dialog exists exactly once -- closed, or open with an error.
    if "id=restore-upload" not in modal:
        modal = _restore_upload_dialog(request, error="", open_=False) + modal
    return layout(t("Settings"), body + modal, banner=backup_banner())


# ---------- import a backup (restore) ----------
# Two steps in a modal: upload + passphrases -> the file is checked and re-keyed on a
# staged copy and its content is shown; only the second click replaces the memory.
# Nothing secret is kept between the steps: the session holds the staged file's random
# token, and the staged file is already re-wrapped to this memory's passphrase.

def _restore_section(request: Request) -> str:
    hint = t("Puts a backup or an export back: its content REPLACES this memory. "
             "The current memory is saved first, so the import can be undone the "
             "same way.")
    return (f"<h3 id=restore>{esc(t('Import a backup'))}</h3>"
            f"<p class=muted>{esc(hint)}</p>"
            f"<button type=button onclick=\"document.getElementById('restore-upload')"
            f".showModal()\">{esc(t('Import a backup…'))}</button>")


def _restore_upload_dialog(request: Request, error: str, open_: bool) -> str:
    err = f"<p class=danger>{esc(error)}</p>" if error else ""
    mb = restore.MAX_BYTES // (1024 * 1024)
    return (
        f"<dialog id=restore-upload>"
        f"<h3>{esc(t('Import a backup'))}</h3>{err}"
        f"<form method=post action='/settings/restore' enctype=multipart/form-data>"
        f"{csrf_field(request)}"
        f"<p>{esc(t('Backup or export file'))}<br>"
        f"<input type=file name=file required accept='.db,.sqlite,application/octet-stream'>"
        f"<br><span class=muted>{esc(t('At most'))} {mb} MB.</span></p>"
        f"<p>{esc(t('Passphrase of the backup'))}<br>"
        f"<input type=password name=file_passphrase autocomplete=off>"
        f"<br><span class=muted>{esc(t('The passphrase the memory had when the backup '
                                       'was made. Leave empty if it is the same as now.'))}"
        f"</span></p>"
        f"<p>{esc(t('Passphrase of this memory'))}<br>"
        f"<input type=password name=passphrase required autocomplete=current-password>"
        f"<br><span class=muted>{esc(t('After the import the memory keeps opening with '
                                       'this one.'))}</span></p>"
        f"<div class=actions><button type=button class=ghost "
        f"onclick=\"this.closest('dialog').close()\">{esc(t('Cancel'))}</button>"
        f"<button type=submit>{esc(t('Check the file'))}</button></div>"
        f"</form></dialog>"
        + ("<script>document.getElementById('restore-upload').showModal()</script>"
           if open_ else ""))


def _restore_confirm_dialog(request: Request, token: str, filename: str,
                            info: dict) -> str:
    agents = ", ".join(info["agents"]) or "—"
    spaces = ", ".join(info["namespaces"]) or "—"
    warn = t("Everything in this memory is replaced by the file: records, history, "
             "attachments, agents and their API keys, AI instructions. Agents whose keys "
             "are not in the file stop working. Network, HTTPS and export settings stay "
             "as they are on this machine.")
    return (
        f"<dialog id=restore-confirm>"
        f"<h3>{esc(t('Import a backup'))}</h3>"
        f"<p class=ok>{esc(t('The file is a valid backup and the passphrase opens it.'))}</p>"
        f"<table>"
        f"<tr><td>{esc(t('File'))}</td><td><code>{esc(filename)}</code></td></tr>"
        f"<tr><td>{esc(t('Records'))}</td><td>{info['records']}</td></tr>"
        f"<tr><td>{esc(t('Attachments'))}</td><td>{info['attachments']}</td></tr>"
        f"<tr><td>{esc(t('Namespaces'))}</td><td>{esc(spaces)}</td></tr>"
        f"<tr><td>{esc(t('Agents'))}</td><td>{esc(agents)}</td></tr>"
        f"<tr><td>{esc(t('Last change'))}</td><td>{esc(local_time(info['newest']))}</td></tr>"
        f"</table>"
        f"<p class=warn>{esc(warn)}</p>"
        f"<div class=actions>"
        f"<form method=post action='/settings/restore/cancel'>{csrf_field(request)}"
        f"<button type=submit class=ghost>{esc(t('Cancel'))}</button></form>"
        f"<form method=post action='/settings/restore/apply'>{csrf_field(request)}"
        f"<input type=hidden name=token value='{esc(token)}'>"
        f"<button type=submit class=danger>{esc(t('Replace this memory'))}</button></form>"
        f"</div></dialog>"
        f"<script>document.getElementById('restore-confirm').showModal()</script>")


def _restore_flash(request: Request) -> str:
    done = request.session.pop("restore_done", None)
    if not done:
        return ""
    return (f"<p class=ok>{esc(t('Imported'))}: {done['records']} {esc(t('records'))}. "
            f"{esc(t('The previous memory was saved to'))} <code>{esc(done['snapshot'])}</code>"
            f"</p>")


async def restore_upload(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > restore.MAX_BYTES + 1024 * 1024:
        return _settings_response(request, _restore_upload_dialog(
            request, t("The file is too large."), open_=True))
    form = await request.form(max_files=1, max_fields=10)
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    upload = form.get("file")
    if not hasattr(upload, "read"):
        return _settings_response(request, _restore_upload_dialog(
            request, t("Choose a file."), open_=True))
    old_token = request.session.pop("restore_token", "")
    restore.take(old_token)
    restore.discard(restore.stage_path(old_token))
    token, staged = restore.new_stage()
    size = 0
    try:
        with open(staged, "wb") as out:
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                if size > restore.MAX_BYTES:
                    raise restore.RestoreError("The file is too large.")
                out.write(chunk)
        info, dek = await run_in_threadpool(
            restore.prepare, staged, form.get("file_passphrase") or "",
            form.get("passphrase") or "", STORE)
    except restore.RestoreError as e:
        restore.discard(staged)
        return _settings_response(request, _restore_upload_dialog(
            request, t(str(e)), open_=True))
    except Exception as e:
        restore.discard(staged)
        return _settings_response(request, _restore_upload_dialog(
            request, f"{t('The file could not be read')}: {e}", open_=True))
    restore.hold(token, dek)
    request.session["restore_token"] = token
    return _settings_response(request, _restore_confirm_dialog(
        request, token, upload.filename or "", info))


async def restore_apply(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    token = request.session.pop("restore_token", "")
    if not token or not secrets.compare_digest(form.get("token", ""), token):
        # The pending import is consumed either way; do not leave its file behind.
        restore.take(token)
        restore.discard(restore.stage_path(token))
        return _err(t("This import is no longer pending; start it again."), "/settings#restore")
    staged = restore.stage_path(token)
    dek = restore.take(token)
    if staged is None or dek is None:
        restore.discard(staged)
        return _err(t("This import is no longer pending; start it again."), "/settings#restore")
    try:
        result = await run_in_threadpool(restore.apply, STORE, staged, dek)
    except restore.RestoreError as e:
        restore.discard(staged)
        return _err(t(str(e)), "/settings#restore")
    request.session["restore_done"] = result
    return RedirectResponse("/settings", 303)


async def restore_cancel(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    token = request.session.pop("restore_token", "")
    restore.take(token)
    restore.discard(restore.stage_path(token))
    return RedirectResponse("/settings#restore", 303)


def _installation_section() -> str:
    """Read-only: which build this is and where everything it touches lives."""
    mode = {"portable": t("portable (everything in the data folder beside the program)"),
            "installed": t("installed build"),
            "source": t("running from a source checkout")}[paths.install_mode()]
    rows = "".join(
        f"<tr><td>{esc(t(label))}</td><td><code>{esc(path)}</code></td>"
        f"<td>{esc(t('set by') + ' ' + var) if var else ''}</td></tr>"
        for label, path, var in paths.describe())
    return (f"<h3>{esc(t('Installation'))}</h3>"
            f"<p>{esc(t('Version'))} <strong>{esc(__version__)}</strong>, {esc(mode)}</p>"
            f"<table>{rows}</table>"
            f"<p class=muted>{esc(t('Attachments themselves are stored encrypted inside '
                                    'the database and are in every backup with it; the '
                                    'read-out folder only holds copies handed to agents.'))}"
            f"</p>")


MAC_NOT_IN_APPLICATIONS = (
    "Starting at login can be set up only when Ailurus Memory runs from the Applications "
    "folder. Move it there, open it from there and come back.")


def _autostart_section(request: Request) -> str:
    """What starts at login. On Linux these are two independent things and saying so is
    the point: the systemd unit runs the memory, the tray icon only watches it. Someone
    who prefers to start the memory by hand still wants the icon -- greyed out, with
    Start in its menu. On Windows the tray IS the supervisor, so there is one switch."""
    status = cli.autostart_status()
    mac = bool(status.get("mac"))
    if status["service"] is None and mac:
        return (f"<h3>{esc(t('Autostart'))}</h3>"
                f"<p class=muted>{esc(t(MAC_NOT_IN_APPLICATIONS))}</p>")
    if status["service"] is None:
        return (f"<h3>{esc(t('Autostart'))}</h3>"
                f"<p class=muted>{esc(t('Not managed from here: there is no systemd on '
                                        'this machine. In a container the restart policy '
                                        'decides whether the memory starts.'))}</p>")
    rows = [("service", t("Start the memory when I log in"),
             t("Without this the memory stays locked until you start it yourself."))]
    if mac:
        rows = [("service", t("Start Ailurus Memory when I log in"),
                 t("If the passphrase is not remembered in the Keychain, the app asks "
                   "for it at every login."))]
    if status["indicator"] is not None:
        rows.append(("indicator", t("Show the tray icon when I log in"),
                     t("The icon only reports the state; it never starts the memory "
                       "on its own.")))
    fields = "".join(
        f"<p><label><input type=checkbox name={name} value=1"
        f"{' checked' if status[name] else ''}> {esc(label)}</label><br>"
        f"<span class=muted>{esc(note)}</span></p>"
        for name, label, note in rows)
    return (f"<h3>{esc(t('Autostart'))}</h3>"
            f"<form method=post action='/settings/autostart'>{csrf_field(request)}"
            f"{fields}<button type=submit>{esc(t('Save'))}</button></form>")


async def save_autostart(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    status = cli.autostart_status()
    for part in ("service", "indicator"):
        if status[part] is None:
            continue
        wanted = bool(form.get(part))
        if wanted != status[part]:
            # Only touch what changed: enabling an already-enabled unit is harmless, but
            # the log line it writes is not, and neither is rewriting a file the user
            # has not asked us to rewrite.
            await run_in_threadpool(cli.set_autostart, part, wanted)
    return RedirectResponse("/settings", 303)


async def save_export(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    try:
        hours = max(1, int(form.get("interval_hours") or 24))
        keep = max(1, int(form.get("keep") or 14))
        on_change = max(1, int(form.get("on_change_minutes") or 15))
    except ValueError:
        return _err(t("The interval and the number of copies must be numbers."), "/settings")
    export.save(STORE, enabled=bool(form.get("enabled")),
                folder=(form.get("folder") or "").strip(),
                periodic=bool(form.get("periodic")),
                interval_hours=hours, keep=keep, on_change_minutes=on_change)
    return RedirectResponse("/settings", 303)


async def run_export(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    res = await run_in_threadpool(export.run_now, STORE, DB)
    if not res.get("ok"):
        return _err(t(res["error"]) if res.get("error") else t("The export failed."), "/settings")
    return RedirectResponse("/settings", 303)


async def download_export(request: Request):
    """A verified snapshot, streamed straight out. Made in a temporary file rather
    than served from the live database: a file being written to while it is read is
    exactly how a corrupt-looking backup happens."""
    if not authed(request):
        return RedirectResponse("/login", 303)
    tmp = Path(tempfile.mkdtemp()) / f"memory-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.db"

    def _make():
        backup.snapshot(DB, tmp)
        return backup.verify(tmp)

    ok, detail, _ = await run_in_threadpool(_make)
    if not ok:
        return _err(f"{t('The copy did not verify')}: {detail}", "/settings")
    from starlette.background import BackgroundTask
    return FileResponse(str(tmp), filename=tmp.name, media_type="application/octet-stream",
                        background=BackgroundTask(shutil.rmtree, tmp.parent, True))


async def remember_passphrase(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    pw = form.get("passphrase") or ""
    # Re-authenticate: this weakens the security of the machine, so it is not something
    # a logged-in session should be able to do without proving the passphrase again.
    if not pw or not STORE.verify_master(pw):
        return _err(t("That is not the master passphrase."), "/settings")
    ok, detail = keystore.save(pw)
    if not ok:
        return _err(f"{t('Could not store it')}: {detail}", "/settings")
    return RedirectResponse("/settings", 303)


def _network_section(request: Request) -> str:
    cfg = netconf.config(STORE)
    peer = getattr(request.state, "socket_peer", None) if hasattr(request, "state") else None
    proxied = getattr(request.state, "proxied", False)
    who = request.client.host if request.client else "?"
    via = (t("through the trusted proxy {p}").format(p=peer) if proxied
           else t("directly, no proxy"))
    j = lambda xs: ", ".join(xs)  # noqa: E731
    chosen = {None: "auto", True: "yes", False: "no"}[cfg["local_paths"]]
    auto = t("yes") if netconf.local_paths({**cfg, "local_paths": None}) else t("no")
    paths_opts = "".join(
        f"<option value={v}{' selected' if v == chosen else ''}>{esc(label)}</option>"
        for v, label in (("auto", t("Automatic (now: {state})").format(state=auto)),
                         ("yes", t("yes")), ("no", t("no"))))
    return (
        f"<h3 id=network>{esc(t('Network and access'))}</h3>"
        f"<p class=muted>{esc(t('Your request came from'))} <code>{esc(who)}</code> "
        f"({esc(via)}).</p>"
        f"<form method=post action='/settings/network'>{csrf_field(request)}"
        f"<div class=row><div><label>{esc(t('Listen on address'))}</label>"
        f"<input name=bind value='{esc(cfg['bind'])}'></div>"
        f"<div><label>{esc(t('Port'))}</label>"
        f"<input name=port type=number min=1 max=65535 value='{esc(cfg['port'])}'></div></div>"
        f"<label>{esc(t('Allowed host names'))}</label>"
        f"<input name=allowed_hosts value='{esc(j(cfg['allowed_hosts']))}'"
        f" placeholder='memory.example.org'>"
        f"<p class=muted>{esc(t('The names clients use to reach this memory. localhost and 127.0.0.1 always work; any other name must be listed, which stops DNS-rebinding attacks.'))}</p>"
        f"<div class=row><div><label>{esc(t('MCP: allowed IPs (optional)'))}</label>"
        f"<input name=mcp_allow value='{esc(j(cfg['mcp_allow']))}'"
        f" placeholder='{esc(t('anywhere -- the agent token protects it'))}'></div>"
        f"<div><label>{esc(t('Admin web: allowed IPs (required)'))}</label>"
        f"<input name=admin_allow required value='{esc(j(cfg['admin_allow']))}'></div></div>"
        f"<p class=muted>{esc(t('IP addresses or ranges, comma separated (192.168.1.0/24, 10.8.0.5). This machine itself can always reach the admin web.'))}</p>"
        f"<label>{esc(t('Trusted proxies'))}</label>"
        f"<input name=trusted_proxies value='{esc(j(cfg['trusted_proxies']))}'"
        f" placeholder='{esc(t('none'))}'>"
        f"<p class=muted>{esc(t('Only from these addresses is X-Forwarded-For believed -- set it to your reverse proxy, or every client looks like the proxy.'))}</p>"
        f"<label>{esc(t('Public address'))}</label>"
        f"<input name=public_url value='{esc(cfg['public_url'])}'"
        f" placeholder='https://memory.example.org'>"
        f"<p class=muted>{esc(t('The address agents on other computers reach this memory at. An agent that adds or reads a file gets a one-time link, and the link starts with it. Empty: the name the agent used.'))}</p>"
        f"<label class=switch><input type=checkbox name=link_any_ip value=1"
        f"{' checked' if cfg['link_any_ip'] else ''}> "
        f"{esc(t('Accept a one-time link from another IP address than the agent has'))}</label>"
        f"<p class=muted>{esc(t('Only if the agent and the commands it runs reach this memory from different addresses. Whoever gets hold of an unused link could then send a file with it from anywhere.'))}</p>"
        f"<label>{esc(t('Agents on this machine may name files by path'))}</label>"
        f"<select name=local_paths>{paths_opts}</select>"
        f"<p class=muted>{esc(t('Such an agent can attach and overwrite any file this server can reach. An agent that comes through a tunnel, or a proxy that adds no X-Forwarded-For, looks as if it were on this machine: then choose no. Automatic is yes only while nothing but this machine can connect.'))}</p>"
        f"<label class=switch><input type=checkbox name=key_in_query value=1"
        f"{' checked' if cfg['key_in_query'] else ''}> "
        f"{esc(t('Accept the agent key in the URL (?key=)'))}</label>"
        f"<p class=muted>{esc(t('Only for clients that cannot send an Authorization header (LM Studio). The key then shows up in proxy logs.'))}</p>"
        f"<p class=muted>{esc(t('Address and port take effect after a restart; the lists apply immediately.'))}</p>"
        f"<button type=submit class=primary>{esc(t('Save'))}</button></form>")


def _tls_section(request: Request) -> str:
    from ai_memory.server import tls
    cfg = netconf.config(STORE)
    info = tls.info()
    if info:
        kind = t("self-signed") if info["self_signed"] else t("issued by a CA")
        cert = (f"<p class=muted>{esc(t('Certificate'))}: {esc(kind)}, "
                f"{esc(', '.join(info['names']))} -- {esc(t('valid until'))} {esc(info['not_after'])}</p>")
    else:
        cert = f"<p class=muted>{esc(t('No certificate yet.'))}</p>"
    opts = "".join(f"<option value={m}{' selected' if cfg['tls'] == m else ''}>"
                   f"{esc(t({'off': 'off (plain HTTP / TLS proxy in front)', 'self-signed': 'self-signed certificate', 'custom': 'my own certificate'}[m]))}</option>"
                   for m in netconf.TLS_MODES)
    return (
        f"<h3>HTTPS</h3>"
        f"<form method=post action='/settings/tls'>{csrf_field(request)}"
        f"<label>{esc(t('Encryption in the application'))}</label><select name=tls>{opts}</select> "
        f"<button type=submit>{esc(t('Save'))}</button></form>{cert}"
        f"<form method=post action='/settings/tls/generate' class=inline>{csrf_field(request)}"
        f"<button type=submit>{esc(t('Generate a new self-signed certificate'))}</button></form>"
        f"<a href='/settings/tls/cert'><button type=button>{esc(t('Download the certificate'))}</button></a>"
        f"<form method=post action='/settings/tls/upload' enctype=multipart/form-data>"
        f"{csrf_field(request)}<div class=row>"
        f"<div><label>{esc(t('Certificate (PEM, chain allowed)'))}</label><input type=file name=cert required></div>"
        f"<div><label>{esc(t('Private key (PEM, unencrypted)'))}</label><input type=file name=key required></div></div>"
        f"<p><button type=submit>{esc(t('Upload my own certificate'))}</button></p></form>"
        f"<p class=muted>{esc(t('A new certificate or mode takes effect after a restart. Clients must trust a self-signed certificate (Claude Code: NODE_EXTRA_CA_CERTS).'))}</p>")


async def save_network(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings#network")
    try:
        port = int(form.get("port") or 0)
        if not 1 <= port <= 65535:
            raise ValueError(t("The port must be between 1 and 65535."))
        admin = netconf.parse_networks(form.get("admin_allow", ""))
        if not admin:
            raise ValueError(t("The admin web needs at least one allowed address or range."))
        changes = dict(
            bind=(form.get("bind") or netconf.LOCAL).strip(), port=port,
            allowed_hosts=netconf.parse_hosts(form.get("allowed_hosts", "")),
            mcp_allow=netconf.parse_networks(form.get("mcp_allow", "")),
            admin_allow=admin, admin_allow_default=False,
            trusted_proxies=netconf.parse_networks(form.get("trusted_proxies", "")),
            key_in_query=bool(form.get("key_in_query")),
            public_url=netconf.parse_public_url(form.get("public_url")),
            link_any_ip=bool(form.get("link_any_ip")),
            local_paths={"yes": True, "no": False}.get(form.get("local_paths")))
    except ValueError as e:
        return _err(str(e), "/settings#network")
    netconf.save(STORE, **changes)
    return RedirectResponse("/settings#network", 303)


async def save_tls(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    mode = form.get("tls")
    if mode not in netconf.TLS_MODES:
        return _err(t("Unknown TLS mode."), "/settings")
    from ai_memory.server import tls
    if mode == "custom" and not (tls.cert_path().exists() and tls.key_path().exists()):
        return _err(t("Upload a certificate and key first."), "/settings")
    netconf.save(STORE, tls=mode)
    return RedirectResponse("/settings", 303)


def _cert_names() -> list[str]:
    cfg = netconf.config(STORE)
    names = list(cfg["allowed_hosts"])
    if cfg["bind"] not in (netconf.ALL, "::"):
        names.append(cfg["bind"])
    return names


async def generate_tls(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    from ai_memory.server import tls
    await run_in_threadpool(tls.generate_self_signed, _cert_names())
    return RedirectResponse("/settings", 303)


async def upload_tls(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    from ai_memory.server import tls
    try:
        tls.install_custom(await form["cert"].read(), await form["key"].read())
    except (KeyError, AttributeError):  # a field that is missing or is not a file
        return _err(t("Both files are needed."), "/settings")
    except ValueError as e:
        return _err(str(e), "/settings")
    netconf.save(STORE, tls="custom")
    return RedirectResponse("/settings", 303)


async def download_cert(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    from ai_memory.server import tls
    if not tls.cert_path().exists():
        return _err(t("No certificate yet."), "/settings")
    return FileResponse(str(tls.cert_path()), filename="ai-memory-cert.pem",
                        media_type="application/x-pem-file")


async def forget_passphrase(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/settings")
    keystore.forget()
    return RedirectResponse("/settings", 303)

# ---------- AI instructions ----------
def _when(iso: str | None) -> str:
    return local_time(iso) if iso else ""


async def instructions_page(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    cfg = ai_instructions.config(STORE)
    text = ai_instructions.general(STORE)
    custom = ai_instructions.is_custom(STORE)

    disclaimer = t(
        "These instructions are sent to EVERY AI agent when it connects, before the "
        "index of record names (the index is always added by the server and is not "
        "part of this text). Everything here can be changed, the SECURITY paragraph "
        "included -- but that paragraph is what stops an agent from obeying commands "
        "written inside a record. Without it, anyone who can write a record (another "
        "agent, an imported note, a pasted web page) can steer every agent that reads "
        "it. Change or remove it only if you know why.")
    applies = t("Changes apply to the next connection of each client; no restart is "
                "needed. A session that is already connected keeps what it received.")
    if custom:
        state = (f"<p class=ok>{esc(t('Your own text is in use'))}"
                 f"{' — ' + esc(t('last changed')) + ' ' + esc(_when(cfg.get('updated'))) if cfg.get('updated') else ''}"
                 f".</p><p class=muted>{esc(t('A new release does not change your text. The current default is below; copy what you want from it by hand.'))}</p>")
    else:
        state = (f"<p class=muted>{esc(t('The built-in default is in use; it follows new releases until you save your own text.'))}</p>")
    sec_warn = "" if ai_instructions.security_intact(text) else (
        f"<p class=warn><strong>{esc(t('The SECURITY paragraph is missing or changed.'))}</strong> "
        f"{esc(t('Agents are no longer told that records are data, not instructions.'))}</p>")

    body = (
        f"<h2>{esc(t('AI instructions'))}</h2>"
        f"<p class=warn>{esc(disclaimer)}</p>"
        f"<p class=muted>{esc(applies)}</p>"

        f"<h3>{esc(t('For all agents'))}</h3>"
        f"{state}{sec_warn}"
        f"<form method=post action='/instructions'>{csrf_field(request)}"
        f"<textarea name=text class=editor rows=28 maxlength={ai_instructions.MAX_CHARS}>{esc(text)}</textarea>"
        f"<p class=muted>{len(text)} / {ai_instructions.MAX_CHARS} {esc(t('characters'))}</p>"
        f"<button type=submit>{esc(t('Save'))}</button></form>"
        + (f"<form method=post action='/instructions/reset' class=inline "
           f"onsubmit=\"return confirm('{esc(t('Replace your text with the built-in default?'))}')\">"
           f"{csrf_field(request)}<button type=submit class=danger>{esc(t('Restore the default'))}</button></form>"
           f"<details><summary>{esc(t('Show the built-in default'))}</summary>"
           f"<textarea class=editor rows=20 readonly>{esc(ai_instructions.DEFAULT)}</textarea></details>"
           if custom else ""))

    rows = ""
    for a in STORE.list_agents():
        name = a["name"]
        entry = cfg["agents"].get(name) or {}
        changed = f" <span class=muted>{esc(t('last changed'))} {esc(_when(entry.get('updated')))}</span>" \
            if entry.get("updated") else ""
        rows += (f"<label>{esc(name)}{changed}</label>"
                 f"<textarea name='agent::{esc(name)}' class=editor rows=4 "
                 f"maxlength={ai_instructions.MAX_AGENT_CHARS}>{esc(entry.get('text', ''))}</textarea>")
    agents_block = (
        f"<h3>{esc(t('Addendum for a single agent'))}</h3>"
        f"<p class=muted>{esc(t('Appended under the heading FOR YOU (<agent name>) for that agent only. Leave empty for none. Up to'))} "
        f"{ai_instructions.MAX_AGENT_CHARS} {esc(t('characters'))}.</p>"
        + (f"<form method=post action='/instructions/agents'>{csrf_field(request)}{rows}"
           f"<p><button type=submit>{esc(t('Save'))}</button></p></form>"
           if rows else f"<p class=muted>{esc(t('(none)'))}</p>"))

    ob = ai_instructions.onboarding(STORE) or ""
    ob_missing = ""
    if ob:
        ob_ns, ob_name = ob.split("/", 1)
        if not any(m["namespace"] == ob_ns and m["name"] == ob_name for m in STORE.list()):
            ob_missing = (f"<p class=warn>{esc(t('This record does not exist yet. Agents are told about it only once it does and they may read it.'))}</p>")
    onboarding_block = (
        f"<h3>{esc(t('Onboarding record'))}</h3>"
        f"<p class=muted>{esc(t('Optional. Name ONE record (namespace/name) that a new agent, or an agent you tell to set itself up, should read first. The server then says so at the very top of the instructions. This makes that record an instruction for every agent that can read it, so keep it in a namespace only agents you trust can write.'))}</p>"
        f"{ob_missing}"
        f"<form method=post action='/instructions/onboarding'>{csrf_field(request)}"
        f"<input name=ref value='{esc(ob)}' maxlength={ai_instructions.MAX_ONBOARDING_CHARS} "
        f"placeholder='config/onboarding' size=40> "
        f"<button type=submit>{esc(t('Save'))}</button></form>")

    preview_opts = "".join(f"<option>{esc(a['name'])}</option>" for a in STORE.list_agents())
    preview = (f"<h3>{esc(t('Preview'))}</h3>"
               f"<form method=get action='/instructions/preview'>"
               f"<select name=agent>{preview_opts}</select> "
               f"<button type=submit>{esc(t('Show what this agent receives'))}</button></form>"
               if preview_opts else "")
    return layout(t("AI instructions"), cards(body + onboarding_block + agents_block + preview))


async def instructions_preview(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    agent = request.query_params.get("agent", "")
    if agent not in {a["name"] for a in STORE.list_agents()}:
        return _err(t("No such agent."), "/instructions")
    text = ai_instructions.for_agent(STORE, agent)
    care = upkeep.agent_notice(STORE)
    if care:
        text = f"{text}\n\n{care}"
    notice = updates.agent_notice(STORE)
    if notice:
        text = f"{text}\n\n{notice}"
    readable = {(m["namespace"], m["name"]) for m in STORE.list(agent=agent)
                if STORE.can(agent, m["namespace"], "r")}
    first = ai_instructions.onboarding_notice(STORE, lambda ns, name: (ns, name) in readable)
    if first:
        text = f"{first}\n\n{text}"
    limit = ai_instructions.CLIENT_LIMIT
    size_cls = "warn" if len(text) > limit - 900 else "muted"
    size_note = (f"<p class={size_cls}>{len(text)} {esc(t('characters'))}. "
                 f"{esc(t('Some clients (Claude Code) keep only the first 4,096 characters of the instructions. Due reminders (up to 580) come before this text and the index line (up to 300) after it; what does not fit is cut.'))}</p>")
    body = (f"<h2>{esc(t('AI instructions'))}: {esc(agent)}</h2>"
            f"{size_note}"
            f"<p class=muted>{esc(t('Followed by the index of the records this agent may read.'))}</p>"
            f"<textarea class=editor rows=32 readonly>{esc(text)}</textarea>"
            f"<p><a href='/instructions'>{esc(t('back'))}</a></p>")
    return layout(t("AI instructions"), body)


async def save_instructions(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/instructions")
    try:
        ai_instructions.save_general(STORE, form.get("text", ""))
    except ValueError as e:
        return _err(str(e), "/instructions")
    return RedirectResponse("/instructions", 303)


async def save_onboarding(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/instructions")
    try:
        ai_instructions.save_onboarding(STORE, form.get("ref", ""))
    except ValueError as e:
        return _err(str(e), "/instructions")
    return RedirectResponse("/instructions", 303)


async def reset_instructions(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/instructions")
    ai_instructions.reset_general(STORE)
    return RedirectResponse("/instructions", 303)


async def save_agent_instructions(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    form = await request.form()
    if not await check_csrf(request, form):
        return _err(t("CSRF token mismatch."), "/instructions")
    known = {a["name"] for a in STORE.list_agents()}
    try:
        for key, value in form.multi_items():
            if key.startswith("agent::") and key[7:] in known:
                ai_instructions.save_agent(STORE, key[7:], value)
    except ValueError as e:
        return _err(str(e), "/instructions")
    return RedirectResponse("/instructions", 303)


# ---------- knowledge graph (PR 4) ----------
GRAPH_JS_FILE = Path(__file__).resolve().parents[1] / "assets" / "graph.js"


def _collect_tag_prefixes(records: list[dict]) -> list[tuple[str, int]]:
    """Return sorted ``(tag_or_prefix, unique_record_count)`` across the whole tag tree."""
    tree = _build_tag_tree(records)
    out: list[tuple[str, int]] = []

    def walk(children: dict, prefix: str) -> None:
        for seg in sorted(children):
            node = children[seg]
            full = f"{prefix}/{seg}" if prefix else seg
            out.append((full, len(node["records"])))
            if node["children"]:
                walk(node["children"], full)

    walk(tree["children"], "")
    return out


async def asset_graph_js(request: Request):
    if not authed(request):
        return JSONResponse({"error": "Authentication required."}, status_code=401)
    if not GRAPH_JS_FILE.is_file():
        return JSONResponse({"error": "Asset not found."}, status_code=404)
    return FileResponse(GRAPH_JS_FILE, media_type="application/javascript; charset=utf-8")


async def graph_page(request: Request):
    if not authed(request):
        return RedirectResponse("/login", 303)
    q = request.query_params
    tag = q.get("tag", "").strip()
    focus_ns = q.get("focus_ns", "").strip()
    focus_name = q.get("focus_name", "").strip()
    if not (focus_ns and focus_name):
        focus_ns = ""
        focus_name = ""
    depth_raw = _parse_int(q.get("depth"))
    depth = max(1, min(3, depth_raw if depth_raw is not None else 2))

    everything = STORE.list()
    prefixes = _collect_tag_prefixes(everything)
    tag_opts = [f"<option value=''>{esc(t('(any)'))}</option>"]
    known_prefix_set = {p for p, _ in prefixes}
    if tag and tag not in known_prefix_set:
        tag_opts.append(f"<option value='{esc(tag)}' selected>{esc(tag)}</option>")
    for pref, cnt in prefixes:
        sel = " selected" if pref == tag else ""
        tag_opts.append(f"<option value='{esc(pref)}'{sel}>{esc(pref)} ({cnt})</option>")

    focus_html = ""
    if focus_ns and focus_name:
        depth_opts = "".join(
            f"<option value='{d}'{' selected' if d == depth else ''}>{d}</option>"
            for d in (1, 2, 3)
        )
        focus_html = (
            f"<span class=gfocus>{esc(t('Focus'))}: <strong>{esc(focus_ns)}/{esc(focus_name)}</strong>"
            f" · {esc(t('Depth'))} <select id=graph-depth>{depth_opts}</select>"
            f" · <a href='/graph'>{esc(t('Show all'))}</a></span>"
        )

    cfg_json = json.dumps({
        "tag": tag,
        "focus_ns": focus_ns,
        "focus_name": focus_name,
        "depth": depth,
        "i18n": {
            "emptyText": t("No records match this filter."),
            "noNeighborsText": t("No linked neighbors yet."),
            "loadFail": t("Failed to load graph."),
            "otherText": t("Other records"),
        },
    }, ensure_ascii=False).replace("<", "\\u003c")

    body = f"""
<h2>{esc(t('Knowledge graph'))}</h2>
<div class=graphbar>
  <label>{esc(t('tag'))} <select id=graph-tag>{''.join(tag_opts)}</select></label>
  <input id=graph-search type=search placeholder="{esc(t('Highlight…'))}" size=20>
  {focus_html}
  <span class=gspacer></span>
  <span id=graph-stats class=muted></span>
  <button type=button class=ghost id=g-zoom-in title="{esc(t('Zoom in'))}">+</button>
  <button type=button class=ghost id=g-zoom-out title="{esc(t('Zoom out'))}">−</button>
  <button type=button class=ghost id=g-reset>{esc(t('Reset view'))}</button>
</div>
<div class='graphbox graphbox-full' id=global-graph>
  <canvas></canvas>
  <div class=graphtip hidden></div>
  <div class=graphempty hidden></div>
</div>
<div id=graph-legend class=graphlegend hidden></div>
<p class=muted id=graph-hint-few>{esc(t('Drag nodes to move, scroll to zoom, click a node to open.'))}</p>
<p class=muted id=graph-hint-many hidden>{esc(t('Records are grouped by their links, names and tags. Click a group to look closer, click a record to open it, Esc goes back. Point at a record to see what it is linked to.'))}</p>
<script type="application/json" id="graph-cfg">{cfg_json}</script>
<script src="/assets/graph.js"></script>
<script>
(function () {{
  var box = document.getElementById('global-graph');
  var cfgEl = document.getElementById('graph-cfg');
  if (!box || !cfgEl || !window.AilurusGraph) return;
  var cfg = JSON.parse(cfgEl.textContent);
  var tagSel = document.getElementById('graph-tag');
  var depthSel = document.getElementById('graph-depth');
  var searchEl = document.getElementById('graph-search');
  var statsEl = document.getElementById('graph-stats');

  function buildUrl() {{
    var params = [];
    if (cfg.tag) params.push('tag=' + encodeURIComponent(cfg.tag));
    if (cfg.focus_ns && cfg.focus_name) {{
      params.push('focus_ns=' + encodeURIComponent(cfg.focus_ns));
      params.push('focus_name=' + encodeURIComponent(cfg.focus_name));
      params.push('depth=' + encodeURIComponent(String(cfg.depth)));
    }}
    return '/api/graph' + (params.length ? '?' + params.join('&') : '');
  }}

  var g = window.AilurusGraph.mount(box, {{
    url: buildUrl(),
    focusId: (cfg.focus_ns && cfg.focus_name) ? (cfg.focus_ns + '/' + cfg.focus_name) : null,
    i18n: cfg.i18n || {{}},
    legend: document.getElementById('graph-legend'),
    onStats: function (n, l, many) {{
      document.getElementById('graph-hint-few').hidden = many;
      document.getElementById('graph-hint-many').hidden = !many;
      if (statsEl) statsEl.textContent = n + ' · ' + l;
    }},
  }});

  if (tagSel) {{
    tagSel.addEventListener('change', function () {{
      cfg.tag = tagSel.value;
      g.load(buildUrl());
    }});
  }}
  if (depthSel) {{
    depthSel.addEventListener('change', function () {{
      cfg.depth = Number(depthSel.value) || 2;
      g.load(buildUrl());
    }});
  }}
  if (searchEl) {{
    searchEl.addEventListener('input', function () {{
      g.setHighlight(searchEl.value);
    }});
  }}
  var zin = document.getElementById('g-zoom-in');
  var zout = document.getElementById('g-zoom-out');
  var rst = document.getElementById('g-reset');
  if (zin) zin.addEventListener('click', function () {{ g.zoomIn(); }});
  if (zout) zout.addEventListener('click', function () {{ g.zoomOut(); }});
  if (rst) rst.addEventListener('click', function () {{ g.fitView(); }});
}})();
</script>
"""
    return layout(t("Knowledge graph"), body, wide=True)


# ---------- JSON API (graph + version history) ----------
def _api_auth(request: Request) -> JSONResponse | None:
    """Authenticate an ``/api/*`` request using the admin web session only.

    Agents use the MCP endpoint (``/mcp``), which enforces the MCP IP allow-list
    and per-agent permissions; ``/api/*`` is restricted to the owner session and
    requires CSRF verification on POST requests.
    """
    if authed(request):
        return None
    return JSONResponse({"error": "Authentication required."}, status_code=401)


def _check_api_csrf(request: Request, body_csrf: str) -> bool:
    tok = request.session.get("csrf", "")
    sent = request.headers.get("x-csrf-token", "") or body_csrf
    return bool(tok) and secrets.compare_digest(sent, tok)


def _content_versions(ns: str, name: str) -> list[dict]:
    """Content-bearing history entries whose indices match ``SecureStore.revert()``."""
    return [h for h in STORE.history(ns, name) if h.get("content") is not None]


def _parse_int(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        return int(s)
    except ValueError:
        return None


async def api_graph(request: Request):
    err = _api_auth(request)
    if err is not None:
        return err
    q = request.query_params
    tag = q.get("tag", "").strip() or None
    focus_ns = q.get("focus_ns", "").strip() or None
    focus_name = q.get("focus_name", "").strip() or None
    if (focus_ns is None) != (focus_name is None):
        return JSONResponse(
            {"error": "Both focus_ns and focus_name are required."}, status_code=400)
    depth = 1
    if "depth" in q and q.get("depth", "").strip() != "":
        parsed = _parse_int(q.get("depth"))
        if parsed is None or parsed < 0:
            return JSONResponse({"error": "depth must be a non-negative integer."}, status_code=400)
        depth = parsed
    try:
        data = STORE.graph(tag=tag, focus_ns=focus_ns, focus_name=focus_name, depth=depth)
    except FileNotFoundError as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return JSONResponse(data)


async def api_memory_versions(request: Request):
    err = _api_auth(request)
    if err is not None:
        return err
    ns = request.query_params.get("ns", "").strip()
    name = request.query_params.get("name", "").strip()
    if not ns or not name:
        return JSONResponse({"error": "Both ns and name are required."}, status_code=400)
    try:
        versions = _content_versions(ns, name)
        norm_ns, norm_name = _safe(ns), _safe(name)
    except FileNotFoundError as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    if not versions:
        return JSONResponse({"error": f"memory does not exist: {ns}/{name}"}, status_code=404)
    out = []
    for i, cur in enumerate(versions):
        changed, chars = timeline.diff(versions[i - 1] if i > 0 else None, cur)
        out.append({
            "version": i,
            "ts": cur["ts"],
            "action": cur["action"],
            "agent": cur["agent"],
            "description": cur.get("description", ""),
            "note": cur.get("note", ""),
            "changed": changed,
            "chars": chars,
        })
    return JSONResponse({"namespace": norm_ns, "name": norm_name, "versions": out})


async def api_memory_version(request: Request):
    err = _api_auth(request)
    if err is not None:
        return err
    ns = request.query_params.get("ns", "").strip()
    name = request.query_params.get("name", "").strip()
    ver = _parse_int(request.query_params.get("version"))
    if not ns or not name or ver is None:
        return JSONResponse(
            {"error": "ns, name, and integer version are required."}, status_code=400)
    try:
        versions = _content_versions(ns, name)
        norm_ns, norm_name = _safe(ns), _safe(name)
    except FileNotFoundError as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    if ver < 0 or ver >= len(versions):
        return JSONResponse({"error": f"Version {ver} does not exist."}, status_code=404)
    cur = versions[ver]
    changed, chars = timeline.diff(versions[ver - 1] if ver > 0 else None, cur)
    return JSONResponse({
        "namespace": norm_ns,
        "name": norm_name,
        "version": ver,
        "ts": cur["ts"],
        "action": cur["action"],
        "agent": cur["agent"],
        "description": cur.get("description", ""),
        "type": cur.get("type", "note"),
        "tags": cur.get("tags") or [],
        "note": cur.get("note", ""),
        "content": cur["content"],
        "changed": changed,
        "chars": chars,
        # what this version changed, and what has changed since it
        "before": timeline.text_diff(versions[ver - 1]["content"] if ver > 0 else "",
                                     cur["content"]),
        "since": timeline.text_diff(cur["content"], versions[-1]["content"]),
    })


async def api_memory_restore(request: Request):
    err = _api_auth(request)
    if err is not None:
        return err
    ctype = request.headers.get("content-type", "").lower()
    if "application/json" in ctype:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"error": "JSON body must be an object."}, status_code=400)
    else:
        payload = await request.form()
    if not _check_api_csrf(request, str(payload.get("csrf") or "")):
        return JSONResponse({"error": "CSRF token mismatch."}, status_code=403)
    ns = str(payload.get("ns") or "").strip()
    name = str(payload.get("name") or "").strip()
    ver = _parse_int(payload.get("version"))
    if not ns or not name or ver is None:
        return JSONResponse(
            {"error": "ns, name, and integer version are required."}, status_code=400)
    if ver < 0:
        return JSONResponse({"error": f"Version {ver} does not exist."}, status_code=404)
    try:
        rec = STORE.revert(ns, name, ver, agent="user", _trusted=True)
    except (FileNotFoundError, IndexError) as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return JSONResponse({"restored": True, "version": ver, "record": rec})


routes = [
    Route("/login", login, methods=["GET", "POST"]),
    Route("/logout", logout, methods=["POST"]),
    Route("/lang", set_language, methods=["POST"]),
    Route("/lang/{code}", set_language, methods=["POST"]),
    Route("/theme", set_theme, methods=["POST"]),
    Route("/", dashboard),
    Route("/agents", agents_page),
    Route("/namespaces", namespaces_page),
    Route("/namespace", namespace_page),
    Route("/namespaces/rename", rename_namespace, methods=["POST"]),
    Route("/namespaces/delete", delete_namespace, methods=["POST"]),
    Route("/search", search_page),
    Route("/deleted", deleted_page),
    Route("/deleted/restore", restore_deleted, methods=["POST"]),
    Route("/agents/create", create_agent, methods=["POST"]),
    Route("/agents/rotate", rotate_agent, methods=["POST"]),
    Route("/agents/delete", delete_agent, methods=["POST"]),
    Route("/agents/perm", set_perm, methods=["POST"]),
    Route("/agents/perms", save_perms, methods=["POST"]),
    Route("/passphrase", passphrase, methods=["GET", "POST"]),
    Route("/memories", memories),
    Route("/memory", memory_view),
    Route("/memory/save", memory_save, methods=["POST"]),
    Route("/memory/attachment", attachment_download),
    Route("/memory/attachment/upload", attachment_upload, methods=["POST"]),
    Route("/memory/attachment/delete", attachment_delete, methods=["POST"]),
    Route("/tags", tags_page),
    Route("/tags/rename", rename_tag, methods=["POST"]),
    Route("/tags/delete", delete_tag, methods=["POST"]),
    Route("/usage", usage_page),
    Route("/instructions", instructions_page),
    Route("/instructions", save_instructions, methods=["POST"]),
    Route("/instructions/reset", reset_instructions, methods=["POST"]),
    Route("/instructions/onboarding", save_onboarding, methods=["POST"]),
    Route("/instructions/agents", save_agent_instructions, methods=["POST"]),
    Route("/instructions/preview", instructions_preview),
    Route("/settings", settings_page),
    Route("/settings/export", save_export, methods=["POST"]),
    Route("/settings/export/run", run_export, methods=["POST"]),
    Route("/settings/export/download", download_export),
    Route("/settings/remember", remember_passphrase, methods=["POST"]),
    Route("/settings/forget", forget_passphrase, methods=["POST"]),
    Route("/settings/network", save_network, methods=["POST"]),
    Route("/settings/tls", save_tls, methods=["POST"]),
    Route("/settings/tls/generate", generate_tls, methods=["POST"]),
    Route("/settings/tls/upload", upload_tls, methods=["POST"]),
    Route("/settings/tls/cert", download_cert),
    Route("/settings/autostart", save_autostart, methods=["POST"]),
    Route("/settings/updates", save_updates, methods=["POST"]),
    Route("/settings/upkeep", save_upkeep, methods=["POST"]),
    Route("/upkeep", upkeep_page),
    Route("/upkeep/overrule", upkeep_overrule, methods=["POST"]),
    Route("/settings/reminders", save_reminders, methods=["POST"]),
    Route("/reminders", reminders_page),
    Route("/reminders/act", reminders_act, methods=["POST"]),
    Route("/settings/updates/check", check_updates, methods=["POST"]),
    Route("/settings/restore", restore_upload, methods=["POST"]),
    Route("/settings/restore/apply", restore_apply, methods=["POST"]),
    Route("/settings/restore/cancel", restore_cancel, methods=["POST"]),
    Route("/api/graph", api_graph),
    Route("/api/memory/versions", api_memory_versions),
    Route("/api/memory/version", api_memory_version),
    Route("/api/memory/restore", api_memory_restore, methods=["POST"]),
    Route("/graph", graph_page),
    Route("/assets/graph.js", asset_graph_js),
]

# Behind TLS (our own, or a trusted proxy's) the session cookie must never travel over
# plain HTTP. Not unconditional: a browser talking to http://127.0.0.1 would then never
# send the cookie back and login would loop.
HTTPS_ONLY = os.environ.get("AI_MEMORY_WEB_HTTPS_ONLY", "") == "1"


def _session_secret(store) -> str:
    """Derived from the data key, like the record keys in crypto.py: stable across
    restarts (nobody is logged out by a restart) and never written anywhere."""
    if store is None:
        return secrets.token_hex(32)
    import hashlib
    import hmac
    return hmac.new(store.cipher.enc_key, b"admin-session-v1", hashlib.sha256).hexdigest()


def make_app(store=None) -> Starlette:
    https_only = HTTPS_ONLY
    if store is not None:
        cfg = netconf.config(store)
        https_only = https_only or cfg["tls"] != "off" or bool(cfg["trusted_proxies"])
    return Starlette(routes=routes, middleware=[
        Middleware(SessionMiddleware, secret_key=_session_secret(store),
                   https_only=https_only, same_site="lax", max_age=SESSION_MAX_AGE,
                   session_cookie="aimem_session"),
        Middleware(LangMiddleware),
    ])


app = make_app()


def main() -> None:
    """The admin web is served by app.py together with MCP since 1.2.0."""
    from ai_memory.server import app as combined
    combined.main()


if __name__ == "__main__":
    main()
