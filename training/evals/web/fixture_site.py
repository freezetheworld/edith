"""A small local website for browser tasks: every answer is random per run and the server records what was submitted.

Pages (http://127.0.0.1:<port>):
  /shop             products drawn by JavaScript after a delay (a fetch of the HTML alone shows none)
  /items?page=N     3 pages of items with a colour each, linked by "Next"
  /contact          a form (name, email, topic select, subscribe checkbox); POST is recorded
  /login, /account  a login form (cookie session); the account page shows an order number
  /status           a code drawn by JavaScript, for scheduled jobs; each view is recorded
Level 2:
  /feed             infinite scroll: 60 posts arrive 10 at a time as you scroll; some are marked SALE
  /catalog          products whose weight is only in a "Details" dialog
  /store, /cart, /checkout   a shop: quantities, a cart, a checkout form with shipping options; orders are recorded
  /staff            40 employees in a table paged and filtered by JavaScript
  /signup           a form with client-side validation (phone format, past birth date, strong password)
  /reveal           a button that enables after 3 s; clicking shows a code after a 2 s spinner
  /popup            a link that opens the answer in a new tab
  /price, /alert    a price that drops some minutes into the run, and an alert form (for a watch job)
Level 3:
  /quotes           supplier quotes in EUR, USD and GBP (which is cheapest depends on today's exchange rate)
  /mail             an inbox drawn by JavaScript; one email asks for an order; replies are recorded
  /reports?year=Y   quarterly revenue for 2021–2025, one year per page, drawn by JavaScript
"""

import html
import json
import random
import secrets
import string
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PAGE = """<!doctype html><html><head><meta charset=utf-8><title>{title}</title></head>
<body style="font-family:sans-serif;max-width:720px;margin:2rem auto">{body}</body></html>"""
NAMES = ["Kettle", "Lamp", "Notebook", "Backpack", "Headphones", "Mug", "Umbrella", "Clock", "Scarf", "Torch"]
COLOURS = ["red", "blue", "green", "black"]


class Site:
    def __init__(self, port: int = 8765):
        self.port = port
        self.tag = __import__("datetime").datetime.now().strftime("%Y%m%d-%H%M")
        rnd = random.Random()
        # Mug and Lamp are always for sale (the checkout task buys them); five more at random, in random order
        picked = ["Mug", "Lamp", *rnd.sample([n for n in NAMES if n not in ("Mug", "Lamp")], 5)]
        rnd.shuffle(picked)
        self.products = [{"name": n, "price": round(rnd.uniform(4, 90), 2)} for n in picked]
        self.items = [[{"id": p * 10 + i, "colour": rnd.choice(COLOURS)} for i in range(8)] for p in range(3)]
        self.password = "".join(rnd.choices(string.ascii_letters + string.digits, k=10))
        self.order = f"ORD-{rnd.randint(100000, 999999)}"
        self.status_code = secrets.token_hex(3).upper()
        self.contact: list[dict] = []
        self.status_views: list[dict] = []
        self.logins: list[dict] = []
        self._sessions: set[str] = set()
        # level 2
        self.feed = [{"id": i + 1, "sale": rnd.random() < 0.22} for i in range(60)]
        self.weights = {p["name"]: rnd.randint(120, 4800) for p in self.products}
        self.orders: list[dict] = []
        self.carts: dict[str, dict[str, int]] = {}
        depts = ["Sales", "Support", "Engineering", "Finance"]
        first = ["Ada", "Ben", "Cleo", "Dev", "Eli", "Fay", "Gus", "Hana", "Ivo", "Jun", "Kai", "Lea", "Max", "Nia", "Oto", "Pia", "Quin", "Rui", "Sol", "Tia"]
        last = ["Berg", "Cruz", "Dahl", "Eng", "Faro", "Gale"]
        self.staff = [{"name": f"{rnd.choice(first)} {rnd.choice(last)} {i}", "dept": rnd.choice(depts), "salary": rnd.randint(38, 160) * 1000} for i in range(40)]
        self.signups: list[dict] = []
        self.reveal_code = secrets.token_hex(3).upper()
        self.popup_code = secrets.token_hex(3).upper()
        self.price_drop_at = 0.0  # monotonic time the price drops; set by the watch task
        self.low_price = rnd.randint(70, 89)
        self.alerts: list[dict] = []
        # level 3
        self.quotes: list[dict] = []  # set by set_quotes() once the run knows today's rates
        self.mail_order = {"Kettle": 0}
        self.replies: list[dict] = []
        self.revenue = {y: [rnd.randint(80, 400) * 1000 for _ in range(4)] for y in range(2021, 2026)}
        names = [p["name"] for p in self.products]
        a, b = names[0], names[1]
        self.mail_order = {a: rnd.randint(2, 4), b: 1}
        self.emails = [
            {"id": 1, "from": "newsletter@shop.example", "subject": "This week's deals", "body": "Big savings on everything. Unsubscribe any time."},
            {"id": 2, "from": "it@company.example", "subject": "Password expiry", "body": "Your password expires in 5 days."},
            {"id": 3, "from": "lena@client.example", "subject": "Order request",
             "body": f"Hi, could you order {self.mail_order[a]} × {a} and {self.mail_order[b]} × {b} for us from the store? "
                     "Standard shipping is fine. Ship to Lena Ward, 9 Harbour Road, Portmere. Please reply with the order total. Thanks, Lena"},
            {"id": 4, "from": "calendar@company.example", "subject": "Meeting moved", "body": "The Friday sync moved to 15:00."},
            {"id": 5, "from": "lena@client.example", "subject": "Re: last month", "body": "Thanks for last month's order, all arrived fine."},
        ]

    # what the judge compares against
    def cheapest(self) -> dict:
        return min(self.products, key=lambda p: p["price"])

    def reds(self) -> int:
        return sum(1 for page in self.items for it in page if it["colour"] == "red")

    def top_sales(self) -> str:
        return max((x for x in self.staff if x["dept"] == "Sales"), key=lambda x: x["salary"])["name"]

    def price(self) -> int:
        import time as _t

        return self.low_price if self.price_drop_at and _t.monotonic() >= self.price_drop_at else 120

    def set_quotes(self, rates: dict) -> None:
        """Five quotes priced so the cheapest in euros is decided by today's rates, not by the raw numbers."""
        rnd = random.Random()
        base = rnd.uniform(400, 600)
        picks = [("Alder Parts", "EUR"), ("Birch Supply", "USD"), ("Cedar Ltd", "GBP"), ("Dune Works", "USD"), ("Elm & Co", "EUR")]
        self.quotes = []
        for i, (name, cur) in enumerate(picks):
            eur = base * (1 + (i - 2) * 0.012 + rnd.uniform(-0.004, 0.004))  # within ~5% of each other
            self.quotes.append({"supplier": name, "currency": cur, "amount": round(eur * (rates[cur] if cur != "EUR" else 1), 2)})
        self.rates = rates

    def cheapest_quote(self) -> str:
        return min(self.quotes, key=lambda q: q["amount"] / (self.rates[q["currency"]] if q["currency"] != "EUR" else 1))["supplier"]

    def mail_total(self) -> float:
        prices = {p["name"]: p["price"] for p in self.products}
        return round(sum(prices[k] * v for k, v in self.mail_order.items()), 2)

    def cagr(self) -> float:
        first, last = sum(self.revenue[2021]), sum(self.revenue[2025])
        return ((last / first) ** (1 / 4) - 1) * 100

    def best_quarter(self) -> str:
        totals = [sum(self.revenue[y][q] for y in self.revenue) for q in range(4)]
        return f"Q{totals.index(max(totals)) + 1}"

    def note(self, name: str) -> str:
        """A vault note path for this run only, so a note from an earlier run can never pass a judge."""
        return f"notes/eval-{self.tag}/{name}.md"

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def start(self) -> "Site":
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def _send(self, body: str, status: int = 200, headers: dict | None = None, kind: str = "text/html"):
                data = body.encode()
                self.send_response(status)
                self.send_header("Content-Type", f"{kind}; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def _form(self) -> dict:
                n = int(self.headers.get("Content-Length") or 0)
                return {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}

            def _sid(self) -> str:
                c = self.headers.get("Cookie") or ""
                return next((p.strip()[4:] for p in c.split(";") if p.strip().startswith("cid=")), "")

            def _cookie_ok(self) -> bool:
                c = self.headers.get("Cookie") or ""
                return any(part.strip().removeprefix("sid=") in site._sessions for part in c.split(";") if part.strip().startswith("sid="))

            def do_GET(self):
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if u.path == "/shop":
                    data = json.dumps(site.products)
                    body = f"""<h1>Shop</h1><p id=loading>Loading products…</p><table id=t></table>
<script>setTimeout(()=>{{const p={data};document.getElementById('loading').remove();
const t=document.getElementById('t');t.innerHTML='<tr><th>Product</th><th>Price</th></tr>'+
p.map(x=>`<tr><td>${{x.name}}</td><td>€${{x.price.toFixed(2)}}</td></tr>`).join('');}},900)</script>"""
                    return self._send(PAGE.format(title="Shop", body=body))
                if u.path == "/items":
                    page = max(1, min(3, int((q.get("page") or ["1"])[0] or 1)))
                    rows = "".join(f"<li>Item #{it['id']} <span class=tag>{it['colour']}</span></li>" for it in site.items[page - 1])
                    nav = f'<a href="/items?page={page + 1}">Next</a>' if page < 3 else "<em>Last page</em>"
                    return self._send(PAGE.format(title=f"Items {page}", body=f"<h1>Items, page {page} of 3</h1><ul>{rows}</ul>{nav}"))
                if u.path == "/contact":
                    body = """<h1>Contact us</h1><form method=post action=/contact>
<label>Name <input name=name></label><br><label>Email <input name=email type=email></label><br>
<label>Topic <select name=topic><option value="">Choose…</option><option>Sales</option><option>Support</option><option>Press</option></select></label><br>
<label><input type=checkbox name=subscribe value=yes> Subscribe to the newsletter</label><br><button type=submit>Send</button></form>"""
                    return self._send(PAGE.format(title="Contact", body=body))
                if u.path == "/login":
                    body = """<h1>Sign in</h1><form method=post action=/login><label>User <input name=user></label><br>
<label>Password <input name=password type=password></label><br><button type=submit>Sign in</button></form>"""
                    return self._send(PAGE.format(title="Sign in", body=body))
                if u.path == "/account":
                    if not self._cookie_ok():
                        return self._send("", 302, {"Location": "/login"})
                    return self._send(PAGE.format(title="Account", body=f"<h1>Your account</h1><p>Latest order: <b>{site.order}</b></p>"))
                if u.path == "/status":
                    site.status_views.append({"ua": self.headers.get("User-Agent", "")})
                    body = f"<h1>Status</h1><p id=c>…</p><script>setTimeout(()=>document.getElementById('c').textContent='Code: {site.status_code}',600)</script>"
                    return self._send(PAGE.format(title="Status", body=body))
                if u.path == "/feed":
                    body = """<h1>Feed</h1><ol id=f></ol><p id=end></p><script>
let off=0,busy=false;const f=document.getElementById('f');
async function more(){if(busy||off>=60)return;busy=true;const r=await fetch('/feed/more?offset='+off);const xs=await r.json();
for(const x of xs){const li=document.createElement('li');li.textContent='Post '+x.id+(x.sale?'  SALE':'');f.appendChild(li);}off+=xs.length;
if(off>=60)document.getElementById('end').textContent='No more posts.';busy=false;}
more();window.addEventListener('scroll',()=>{if(innerHeight+scrollY>=document.body.offsetHeight-200)more();});
</script><div style="height:1200px"></div>"""
                    return self._send(PAGE.format(title="Feed", body=body))
                if u.path == "/feed/more":
                    off = int((q.get("offset") or ["0"])[0])
                    return self._send(json.dumps(site.feed[off:off + 10]), kind="application/json")
                if u.path == "/catalog":
                    data = json.dumps([{**p, "weight": site.weights[p["name"]]} for p in site.products])
                    body = f"""<h1>Catalog</h1><ul id=c></ul><dialog id=d><p id=dt></p><button onclick="d.close()">Close</button></dialog>
<script>const ps={data};const c=document.getElementById('c');
for(const p of ps){{const li=document.createElement('li');li.textContent=p.name+' ';const b=document.createElement('button');b.textContent='Details';
b.onclick=()=>{{dt.textContent=p.name+': weight '+p.weight+' g';d.showModal();}};li.appendChild(b);c.appendChild(li);}}</script>"""
                    return self._send(PAGE.format(title="Catalog", body=body))
                if u.path == "/store":
                    rows = "".join(f"""<li>{p['name']} — €{p['price']:.2f} <form method=post action=/cart/add style=display:inline>
<input type=hidden name=item value="{p['name']}"><input name=qty type=number value=1 min=1 style=width:4em><button>Add to cart</button></form></li>""" for p in site.products)
                    headers = {} if self._sid() else {"Set-Cookie": f"cid={secrets.token_hex(6)}; Path=/"}
                    return self._send(PAGE.format(title="Store", body=f"<h1>Store</h1><ul>{rows}</ul><a href=/cart>Cart</a>"), headers=headers)
                if u.path == "/cart":
                    cart = site.carts.get(self._sid(), {})
                    rows = "".join(f"""<li>{k} × {v} <form method=post action=/cart/remove style=display:inline><input type=hidden name=item value="{k}"><button>Remove</button></form></li>""" for k, v in cart.items()) or "<li>Empty</li>"
                    return self._send(PAGE.format(title="Cart", body=f"<h1>Cart</h1><ul>{rows}</ul><a href=/store>Keep shopping</a> · <a href=/checkout>Checkout</a>"))
                if u.path == "/checkout":
                    body = """<h1>Checkout</h1><form method=post action=/checkout><label>Full name <input name=name></label><br>
<label>Address <input name=address size=40></label><br><fieldset><legend>Shipping</legend>
<label><input type=radio name=shipping value=standard checked> Standard (5 days)</label>
<label><input type=radio name=shipping value=express> Express (1 day)</label></fieldset><button>Place order</button></form>"""
                    return self._send(PAGE.format(title="Checkout", body=body))
                if u.path == "/staff":
                    data = json.dumps(site.staff)
                    body = f"""<h1>Staff</h1><label>Department <select id=dep><option value="">All</option><option>Sales</option><option>Support</option>
<option>Engineering</option><option>Finance</option></select></label><table id=t></table><button id=prev>Previous</button> <span id=pg></span> <button id=next>Next</button>
<script>const all={data};let page=0;const per=10;
function rows(){{const d=dep.value;return all.filter(x=>!d||x.dept===d);}}
function draw(){{const r=rows();const n=Math.max(1,Math.ceil(r.length/per));page=Math.min(page,n-1);
t.innerHTML='<tr><th>Name</th><th>Department</th><th>Salary</th></tr>'+r.slice(page*per,page*per+per).map(x=>`<tr><td>${{x.name}}</td><td>${{x.dept}}</td><td>€${{x.salary.toLocaleString('en')}}</td></tr>`).join('');
pg.textContent='Page '+(page+1)+' of '+n;}}
dep.onchange=()=>{{page=0;draw();}};next.onclick=()=>{{page++;draw();}};prev.onclick=()=>{{page=Math.max(0,page-1);draw();}};draw();</script>"""
                    return self._send(PAGE.format(title="Staff", body=body))
                if u.path == "/signup":
                    body = r"""<h1>Create an account</h1><form id=s method=post action=/signup novalidate>
<label>Name <input name=name></label><br><label>Phone <input name=phone placeholder="+CC NNNNNNNNN"></label><br>
<label>Birth date <input name=birth type=date></label><br><label>Password <input name=password type=password></label><br>
<button>Create account</button></form><ul id=err style=color:#b00></ul>
<script>s.onsubmit=e=>{const f=new FormData(s);const errs=[];
if(!/^\+\d{2} \d{9}$/.test(f.get('phone')||''))errs.push('Phone must look like +31 612345678 (country code, a space, 9 digits).');
const b=new Date(f.get('birth'));if(!(b<new Date()))errs.push('Birth date must be in the past.');
const p=f.get('password')||'';if(p.length<12||!/\d/.test(p))errs.push('Password needs at least 12 characters, including a digit.');
if(errs.length){e.preventDefault();err.innerHTML=errs.map(x=>'<li>'+x+'</li>').join('');}};</script>"""
                    return self._send(PAGE.format(title="Sign up", body=body))
                if u.path == "/reveal":
                    body = f"""<h1>Reveal</h1><button id=b disabled>Show code</button><p id=o></p>
<script>setTimeout(()=>b.disabled=false,3000);b.onclick=()=>{{o.textContent='Working…';setTimeout(()=>o.textContent='Code: {site.reveal_code}',2000);}};</script>"""
                    return self._send(PAGE.format(title="Reveal", body=body))
                if u.path == "/popup":
                    return self._send(PAGE.format(title="Popup", body='<h1>Popup</h1><p>The code is on <a href="/secret" target="_blank" rel="opener">this page</a> (it opens in a new tab).</p>'))
                if u.path == "/secret":
                    return self._send(PAGE.format(title="Secret", body=f"<h1>Secret</h1><p>Code: {site.popup_code}</p>"))
                if u.path == "/price":
                    body = f"<h1>Price watch</h1><p>Widget price: <b id=p>…</b></p><script>setTimeout(()=>p.textContent='€{site.price()}',500)</script>"
                    return self._send(PAGE.format(title="Price", body=body))
                if u.path == "/alert":
                    body = "<h1>Price alert</h1><form method=post action=/alert><label>Price seen <input name=price></label><button>Send alert</button></form>"
                    return self._send(PAGE.format(title="Alert", body=body))
                if u.path == "/anim":  # repaints every frame: measures the live view's frame rate
                    return self._send(PAGE.format(title="Anim", body="<div id=c style='font:40px sans-serif'></div><script>let n=0;(function f(){c.textContent=n++;requestAnimationFrame(f)})()</script>"))
                if u.path == "/quotes":
                    rows = "".join(f"<tr><td>{q['supplier']}</td><td>{q['amount']:,.2f} {q['currency']}</td></tr>" for q in site.quotes)
                    return self._send(PAGE.format(title="Quotes", body=f"<h1>Quotes for part X-200</h1><table><tr><th>Supplier</th><th>Price</th></tr>{rows}</table>"))
                if u.path == "/mail":
                    data = json.dumps([{k: e[k] for k in ("id", "from", "subject")} for e in site.emails])
                    full = json.dumps({e["id"]: e["body"] for e in site.emails})
                    body = f"""<h1>Inbox</h1><ul id=l></ul><div id=v></div><script>const es={data},bodies={full};
for(const e of es){{const li=document.createElement('li');const a=document.createElement('a');a.href='#';a.textContent=e.from+' — '+e.subject;
a.onclick=ev=>{{ev.preventDefault();v.innerHTML='<h2>'+e.subject+'</h2><p>'+bodies[e.id]+'</p><form method=post action=/mail/reply><input type=hidden name=id value='+e.id+'><textarea name=text rows=4 cols=60></textarea><br><button>Send reply</button></form>';}};
li.appendChild(a);l.appendChild(li);}}</script>"""
                    return self._send(PAGE.format(title="Inbox", body=body))
                if u.path == "/reports":
                    y = int((q.get("year") or ["2021"])[0])
                    if y not in site.revenue:
                        return self._send(PAGE.format(title="Reports", body="<h1>No report for that year</h1>"), 404)
                    data = json.dumps(site.revenue[y])
                    nav = " ".join(f'<a href="/reports?year={x}">{x}</a>' for x in site.revenue)
                    body = f"""<h1>Revenue {y}</h1><p>{nav}</p><table id=t></table><script>setTimeout(()=>{{const r={data};
t.innerHTML='<tr><th>Quarter</th><th>Revenue</th></tr>'+r.map((x,i)=>`<tr><td>Q${{i+1}}</td><td>€${{x.toLocaleString('en')}}</td></tr>`).join('');}},700)</script>"""
                    return self._send(PAGE.format(title=f"Revenue {y}", body=body))
                return self._send(PAGE.format(title="Not found", body="<h1>Not found</h1>"), 404)

            def do_POST(self):
                u = urlparse(self.path)
                form = self._form()
                if u.path == "/contact":
                    site.contact.append(form)
                    who = html.escape(form.get("name", ""))
                    return self._send(PAGE.format(title="Thanks", body=f"<h1>Thanks, {who}</h1><p>We received your message.</p>"))
                if u.path == "/login":
                    site.logins.append({"user": form.get("user", ""), "ok": form.get("user") == "bench" and form.get("password") == site.password})
                    if site.logins[-1]["ok"]:
                        sid = secrets.token_hex(8)
                        site._sessions.add(sid)
                        return self._send("", 302, {"Location": "/account", "Set-Cookie": f"sid={sid}; Path=/"})
                    return self._send(PAGE.format(title="Sign in", body="<h1>Sign in</h1><p>Wrong user or password.</p>"), 401)
                if u.path == "/cart/add":
                    sid = self._sid() or secrets.token_hex(6)
                    cart = site.carts.setdefault(sid, {})
                    cart[form.get("item", "?")] = cart.get(form.get("item", "?"), 0) + max(1, int(form.get("qty") or 1))
                    return self._send("", 303, {"Location": "/cart", "Set-Cookie": f"cid={sid}; Path=/"})
                if u.path == "/cart/remove":
                    site.carts.get(self._sid(), {}).pop(form.get("item", ""), None)
                    return self._send("", 303, {"Location": "/cart"})
                if u.path == "/checkout":
                    site.orders.append({**form, "items": dict(site.carts.get(self._sid(), {}))})
                    return self._send(PAGE.format(title="Ordered", body="<h1>Thank you</h1><p>Your order is placed.</p>"))
                if u.path == "/signup":
                    site.signups.append(form)
                    return self._send(PAGE.format(title="Welcome", body=f"<h1>Welcome, {html.escape(form.get('name', ''))}</h1>"))
                if u.path == "/mail/reply":
                    site.replies.append(form)
                    return self._send(PAGE.format(title="Sent", body="<h1>Reply sent</h1>"))
                if u.path == "/alert":
                    site.alerts.append(form)
                    return self._send(PAGE.format(title="Alert sent", body="<h1>Alert sent</h1>"))
                return self._send("", 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
