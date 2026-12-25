"""Учебный магазин: каталог, выбор филиала, корзина и вход на 127.0.0.1."""

from __future__ import annotations

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from kazbot.schedule import now_almaty

# Ведёт себя как настоящая страница монеты (по её коду от 22.12.2026): надпись на кнопке прячется
# в узком окне, лимит виден только в окне выбора филиала, «+» есть и там, где монеты нет,
# а со второй штуки страница спрашивает у сайта, хватает ли монет.
# По коду от 25.12.2026: на отказ 401 страница сама продлевает вход и повторяет запрос, а на отказ 403
# показывает галочку «Я не робот» вместо кнопки и повторяет запрос, когда человек её поставит.
COIN_PAGE = """<!doctype html><meta charset=utf-8><title>Coin</title>
<style>.t{display:none} @media(min-width:1600px){.t{display:inline}}</style>
<h1>%(name)s</h1>
<table><tbody><tr><td>Metal</td><td>Silver</td></tr><tr><td>Weight</td><td>31 g</td></tr></tbody></table>
<div id=buy></div><div id=root></div>
<div class="grecaptcha-badge"><iframe src="/recaptcha/api2/anchor?size=invisible" width=70 height=60></iframe></div>
<h2>See also</h2><button>i</button><button>Buy now</button>
<script>
const ID=%(id)s, MODE=%(mode)s, OPEN=%(open)s, IN_CART=%(in_cart)s;
let ROWS=[], LIMIT=0, busy=-1, robot=false; const n={};
if(OPEN) document.getElementById('buy').innerHTML = `<button onclick="toBasket()">i<span class=t>`+
 (IN_CART?'Added To Basket':'To Basket')+'</span></button><button>Buy now</button>';
async function ask(url, body){
 const r=await fetch(url, body?{method:'POST',body:JSON.stringify(body)}:{});
 if(r.status!==401) return r;
 if((await fetch('/api/v2/refresh-token',{method:'POST',body:'{}'})).ok) return ask(url, body);
 document.cookie='access_token=; Max-Age=0; path=/'; location='/en/login'; await new Promise(()=>{}); }
async function toBasket(){
 if(IN_CART){ location='/en/cart'; return; }
 if(!document.cookie.includes('access_token')){ location='/en/login?redirect=/catalog/'+ID; return; }
 const [l,q]=await Promise.all([ask('/api/cart/v2/calculate/order/limit/'+ID), ask('/api/coin/'+ID+'/quantity')]);
 LIMIT=Number((await l.json()).data.limit)||0; ROWS=await q.json();
 if(!ROWS.some(r=>r.quantity>0)||!LIMIT){ note('Limit is exceeded'); return; }
 draw(); }
function note(t){ const d=document.createElement('div'); d.textContent=t; document.body.append(d); }
function total(){ return Object.values(n).reduce((a,b)=>a+b,0); }
function draw(){ document.getElementById('root').innerHTML =
 `<div class="ant-modal-wrap"><div class="ant-modal"><table><thead><tr><th>Branches</th><th>Limit ${LIMIT} pcs.</th></tr></thead><tbody>`+
 ROWS.map((r,i)=>`<tr><td>${r.name}</td><td><div>`+(n[i]?`<button onclick="n[${i}]--;draw()">-</button><div>${n[i]}</div>`:'')+
 `<button class="${busy===i?'ant-btn-loading':''}" ${total()>=LIMIT?'disabled':''} onclick="plus(${i})">+</button></div></td></tr>`).join('')+
 `</tbody></table><div class="ant-modal-footer">`+(robot?'<iframe src="/recaptcha/api2/anchor?size=normal" width=304 height=78></iframe>':
 `<button class="ant-btn-primary" ${total()?'':'disabled'} onclick="add(3)">Add To Basket</button>`)+
 '<button onclick="root.innerHTML=String()">Cancel</button></div></div></div>'; }
window.onmessage=e=>{ if(e.data==='ticked') add(2); };
async function plus(i){
 if(busy===i) return;
 if(!n[i]){ n[i]=1; draw(); return; }
 busy=i; draw();
 const r=await ask('/api/cart/v2/available/up',{branch_id:ROWS[i].id,coin_id:ID,current_count:n[i],count:1});
 busy=-1; if(r.ok) n[i]++; else note((await r.json()).message);
 draw(); }
async function add(version){
 if(MODE==='silent') return;
 const branches=Object.entries(n).filter(e=>e[1]>0).map(([i,c])=>({branch_id:ROWS[i].id,count:c}));
 const r=await ask('/api/cart/add/'+ID,{branches,recaptcha_version:version});
 if(r.status===403){ if(version===3) setTimeout(()=>{ robot=true; draw(); },300); else note("You didn't passed validation"); return; }
 if(!r.ok){ note((await r.json()).message); return; }
 document.getElementById('root').innerHTML = MODE==='quiet_ok' ? '' : '<div>Goods are successfully added</div>';
 if(MODE==='redirect') location='/en/checkout';
 fetch('/api/cart/v2/count');
}
</script>"""
CART_PAGE = """<h1>Basket</h1><script>fetch('/api/cart/v2');setInterval(async()=>{
 const r=await fetch('/api/cart/v2/count');
 if(r.ok && (await r.json()).pay) fetch('/api/order',{method:'POST',body:'{}'}); },300)</script>"""
CAPTCHA = """<!doctype html><input type=checkbox id=recaptcha-anchor onclick="parent.postMessage('ticked','*')"> Я не робот"""


class FakeShop:
    def __init__(self):
        self.coins: list[dict] = []
        self.branches: dict[int, dict[str, int]] = {}
        self.limit: int | dict[int, int] = 3
        self.exact = False          # False: как сейчас, вместо остатка только 1 («есть») или 0
        self.open = True
        self.closes = "13:00:00"
        self.stock_answer = "list"  # в каком виде отдавать остатки: list | odd (незнакомый)
        self.rename = lambda name: name     # как филиал назван на странице монеты
        self.add_mode: str | dict[int, str] = "ok"
        self.cart: list[dict] = []
        self.hits: list[str] = []
        self.auto_login = False     # главная страница сразу выдаёт вход
        self.session = 1            # действует только вход с этим номером
        self.renews = False         # продлевает ли сайт вход, который перестал действовать
        self.renew_s = 0.0          # сколько думает, прежде чем продлить
        self.answers = threading.Event()        # ответы на add_mode "slow" придут, когда он наступит
        self.notice = ""            # объявление магазина
        self.pay = False            # человек на странице корзины оформляет заказ

    def add_coin(self, id: int, prod: str = "2026-12-22", branches=("Astana branch",), **kw):
        self.coins.append({"id": id, "name": f"COIN {id}", "series": {"id": 1, "name_": "S"},
                           "is_active": 1, "is_sale_mobile_app_only": 0, "price": 41000,
                           "prod_date": prod, "circulation": 1000, "quantity": 5,
                           "material_type": {"id": 3, "name": "Base metals"}, **kw})
        self.branches[id] = dict(branches) if isinstance(branches, dict) else {b: 99 for b in branches}
        return self

    def said(self, n: int) -> int:
        """Остаток в том виде, в каком его показывает сайт."""
        return n if self.exact else min(n, 1)

    def stock(self, cid: int, page: bool = False) -> list[dict]:
        rows = {"Empty branch": 0, **self.branches.get(cid, {})}
        return [{"id": i, "name": self.rename(b) if page and i else b, "quantity": self.said(n)}
                for i, (b, n) in enumerate(rows.items())]

    def limit_of(self, cid: int) -> int:
        return self.limit if isinstance(self.limit, int) else self.limit.get(cid, 1)

    def mode(self, cid: int) -> str:
        return self.add_mode if isinstance(self.add_mode, str) else self.add_mode.get(cid, "ok")

    def count(self, prefix: str) -> int:
        return sum(h.startswith(prefix) for h in self.hits)

    def __enter__(self):
        shop = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def reply(self, body, code=200, ctype="text/html; charset=utf-8", **headers):
                if not isinstance(body, (bytes, str)):
                    body, ctype = json.dumps(body), "application/json"
                raw = body.encode() if isinstance(body, str) else body
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                for k, v in headers.items():
                    self.send_header(k.replace("_", "-"), v)
                self.end_headers()
                self.wfile.write(raw)

            @property
            def logged(self):
                return f"access_token={shop.session};" in (self.headers.get("Cookie") or "") + ";"

            def do_GET(self):
                path = self.path.split("?")[0]
                shop.hits.append("GET " + path)
                if path == "/api/catalogue":
                    return self.reply({"content": [{**c, "quantity": shop.said(c["quantity"])} for c in shop.coins],
                                       "pagination": {}})
                if path == "/api/working-hours":
                    return self.reply({"data": {"status": shop.open, "start_time": "10:00:00",
                                                "close_time": shop.closes, "text": shop.notice}})
                if path == "/recaptcha/api2/anchor":
                    return self.reply(CAPTCHA)
                if path == "/api/cart/v2":
                    rows = [{"branch": {"name": c["branch"]}, "carts": [
                        {"coin": {"id": c["coin"]}, "count": c["count"], "reserved_at": c["at"]}]} for c in shop.cart]
                    return self.reply({"data": rows} if self.logged else {}, 200 if self.logged else 401)
                if path == "/api/release-plans/soon-on-sale":
                    return self.reply({"data": []})
                if path.startswith("/api/cart/v2/calculate/order/limit/"):
                    return self.reply({"data": {"limit": shop.limit_of(int(path.rsplit("/", 1)[1]))}}
                                      if self.logged else {}, 200 if self.logged else 401)
                m = re.fullmatch(r"/api/coin/(\d+)(/quantity)?", path)
                if m and m.group(2):
                    return self.reply(shop.stock(int(m.group(1)), page=True) if self.logged else {},
                                      200 if self.logged else
                                      401 if "access_token=" in (self.headers.get("Cookie") or "") else 403)
                if m:
                    return self.reply({"data": {"id": int(m.group(1)), "branch_quantity":
                                                shop.stock(int(m.group(1))) if shop.stock_answer == "list"
                                                else {"quantity": 5}}})
                if path == "/api/cart/v2/count":
                    total = sum(c["count"] for c in shop.cart)
                    return self.reply({"data": {"total_count": total}, "pay": shop.pay} if self.logged else {},
                                      200 if self.logged else 401)
                if path == "/en/login":
                    if "ok=1" in self.path:
                        shop.session += 1
                        return self.reply("ok", Set_Cookie=f"access_token={shop.session}; Path=/; Max-Age=3600")
                    return self.reply("<h1>Login</h1>")
                m = re.fullmatch(r"/en/catalog/(\d+)", path)
                if m:
                    cid = int(m.group(1))
                    page = COIN_PAGE
                    for key, value in {"name": f"COIN {cid}", "id": cid, "mode": json.dumps(shop.mode(cid)),
                                       "open": json.dumps(shop.open),
                                       "in_cart": json.dumps(any(c["coin"] == cid for c in shop.cart))}.items():
                        page = page.replace(f"%({key})s", str(value))
                    return self.reply(page)
                if path == "/en/cart":
                    return self.reply(CART_PAGE)
                if path == "/en/checkout":
                    return self.reply("<h1>Checkout</h1><p>%d</p>" % len(shop.cart))
                if path in ("/en", "/en/catalog"):
                    cookie = {"Set_Cookie": f"access_token={shop.session}; Path=/; Max-Age=3600"} \
                        if shop.auto_login else {}
                    return self.reply("<h1>Catalog</h1><a href=/en/cart>Cart</a>", **cookie)
                self.reply({"message": "not found"}, 404)

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                shop.hits.append("POST " + self.path)
                if self.path == "/api/order":
                    shop.cart.clear()
                    shop.pay = False
                    return self.reply({"data": {"id": 1}})
                if self.path == "/api/v2/refresh-token":
                    time.sleep(shop.renew_s)
                    if not shop.renews:
                        return self.reply({}, 401)
                    return self.reply({}, Set_Cookie=f"access_token={shop.session}; Path=/; Max-Age=3600")
                if self.path == "/api/cart/v2/available/up":
                    d = json.loads(body)
                    names = list({"Empty branch": 0, **shop.branches.get(d["coin_id"], {})}.values())
                    enough = d["current_count"] + d["count"] <= names[d["branch_id"]]
                    return self.reply({"message": "Success" if enough else "Insufficient quantity"},
                                      200 if enough else 422)
                cid = int(self.path.rsplit("/", 1)[1])
                mode = shop.mode(cid)
                if mode == "login" or not self.logged:
                    return self.reply({"message": "Unauthenticated"}, 401)
                robot = json.loads(body).get("recaptcha_version") == 3
                if mode == "captcha" and robot or mode == "captcha_bad":
                    return self.reply({"message": "Forbidden"}, 403)
                if mode == "slow":
                    shop.answers.wait(20)
                if mode == "error":
                    return self.reply({"message": "Server error"}, 500)
                if mode == "limit":
                    return self.reply({"message": "Limit is exceeded"}, 422)
                rows = list({"Empty branch": 0, **shop.branches[cid]}.items())
                sent = [(*rows[b["branch_id"]], b["count"]) for b in json.loads(body)["branches"]]
                if any(count > there for _, there, count in sent):
                    return self.reply({"message": "Insufficient quantity of goods in stock"}, 422)
                for name, _, count in sent:
                    page_name = shop.rename(name) if name != "Empty branch" else name
                    shop.cart.append({"coin": cid, "branch": page_name, "count": count,
                                      "at": f"{now_almaty():%Y-%m-%d %H:%M:%S}"})
                self.reply({"message": "Success"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *a):
        self.server.shutdown()
        self.server.server_close()
