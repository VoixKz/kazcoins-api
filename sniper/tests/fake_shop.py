"""Учебный магазин: каталог, выбор филиала, корзина и вход на 127.0.0.1."""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

COIN_PAGE = """<!doctype html><meta charset=utf-8><title>Coin</title>
<h1>%(name)s</h1><p>Limit %(limit)s pcs.</p>
<table><tbody><tr><td>Metal</td><td>Silver</td></tr><tr><td>Weight</td><td>31 g</td></tr></tbody></table>
<button onclick="openModal()">To Basket</button>
<a href="/en/checkout">Checkout</a>
<div id=root></div>
<script>
const ID=%(id)s, ROWS=%(rows)s, MODE=%(mode)s;
const n={};
function openModal(){ setTimeout(()=>{ document.getElementById('root').innerHTML =
 '<div class="ant-modal-wrap"><div class="ant-modal"><table><tbody>'+ROWS.map((r,i)=>
 `<tr><td>${r.name}</td><td><button onclick="plus(${i},-1)">-</button><b id=q${i}>0</b>`+
 (r.stock?`<button onclick="plus(${i},1)">+</button>`:`<button disabled>+</button>`)+`</td></tr>`).join('')+
 '</tbody></table><div class="ant-modal-footer"><button>Cancel</button>'+
 '<button class="ant-btn-primary" onclick="add()">Add to cart</button></div></div></div>'; },150); }
function plus(i,d){ n[i]=(n[i]||0)+d; document.getElementById('q'+i).textContent=n[i]; }
async function add(){
 if(MODE==='silent') return;
 const branches=Object.entries(n).filter(e=>e[1]>0).map(([i,c])=>({branch_id:+i,name:ROWS[i].name,count:c}));
 const r=await fetch('/api/cart/add/'+ID,{method:'POST',body:JSON.stringify({branches})});
 if(r.status===401){ location='/en/login'; return; }
 if(!r.ok) return;
 document.getElementById('root').innerHTML = MODE==='quiet_ok' ? '' : '<div>Successfully added</div>';
 if(MODE==='redirect') location='/en/checkout';
 fetch('/api/cart/v2/count');
}
</script>"""


class FakeShop:
    def __init__(self):
        self.coins: list[dict] = []
        self.branches: dict[int, list[str]] = {}
        self.limit = 3
        self.add_mode: str | dict[int, str] = "ok"
        self.cart: list[dict] = []
        self.hits: list[str] = []
        self.auto_login = False     # главная страница сразу выдаёт вход
        self.session = 1            # действует только вход с этим номером

    def add_coin(self, id: int, prod: str = "2026-12-22", branches=("Astana branch",), **kw):
        self.coins.append({"id": id, "name": f"COIN {id}", "series": {"id": 1, "name_": "S"},
                           "is_active": 1, "is_sale_mobile_app_only": 0, "price": 41000,
                           "prod_date": prod, "circulation": 1000, "quantity": 5, **kw})
        self.branches[id] = list(branches)
        return self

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
                    return self.reply({"content": shop.coins, "pagination": {}})
                if path == "/api/working-hours":
                    return self.reply({"data": {"status": True, "start_time": "10:00:00",
                                                "close_time": "13:00:00"}})
                if path == "/api/release-plans/soon-on-sale":
                    return self.reply({"data": []})
                if path == "/api/cities":
                    return self.reply({"data": [{"id": 1, "name": "Astana"}, {"id": 2, "name": "Almaty"}]})
                if path.startswith("/api/cart/v2/calculate/order/limit/"):
                    return self.reply({"data": {"limit": shop.limit}})
                if path == "/api/cart/v2/count":
                    return self.reply({"data": len(shop.cart)}, 200 if self.logged else 401)
                if path == "/en/login":
                    if "ok=1" in self.path:
                        shop.session += 1
                        return self.reply("ok", Set_Cookie=f"access_token={shop.session}; Path=/; Max-Age=3600")
                    return self.reply("<h1>Login</h1>")
                m = re.fullmatch(r"/en/catalog/(\d+)", path)
                if m:
                    cid = int(m.group(1))
                    names = shop.branches.get(cid, [])
                    rows = [{"name": "Empty branch", "stock": False}] + \
                           [{"name": b, "stock": True} for b in names]
                    return self.reply(COIN_PAGE % {
                        "name": f"COIN {cid}", "limit": shop.limit, "id": cid,
                        "rows": json.dumps(rows), "mode": json.dumps(shop.mode(cid))})
                if path == "/en/checkout":
                    return self.reply("<h1>Checkout</h1><p>%d</p>" % len(shop.cart))
                if path in ("/en", "/en/catalog"):
                    cookie = {"Set_Cookie": f"access_token={shop.session}; Path=/; Max-Age=3600"} \
                        if shop.auto_login else {}
                    return self.reply("<h1>Catalog</h1><a href=/en/checkout>Cart</a>", **cookie)
                self.reply({"message": "not found"}, 404)

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                shop.hits.append("POST " + self.path)
                cid = int(self.path.rsplit("/", 1)[1])
                mode = shop.mode(cid)
                if mode == "login" or not self.logged:
                    return self.reply({"message": "Unauthenticated"}, 401)
                if mode == "error":
                    return self.reply({"message": "Server error"}, 500)
                if mode == "limit":
                    return self.reply({"message": "Limit is exceeded"}, 422)
                for b in json.loads(body)["branches"]:
                    shop.cart.append({"coin": cid, "branch": b["name"], "count": b["count"]})
                self.reply({"message": "Success"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *a):
        self.server.shutdown()
        self.server.server_close()
