"""セール割引率ランキング（/sale/）を作る。build_seo.py の途中から exec で呼ばれ、そのグローバル変数を使う。

「本当に今買いか」を、見せかけの〇%OFF（定価を基準にした割引）ではなく、自分たちが毎朝取っている実売価格の履歴で判定する。
  - 今の価格   … その日の巡回で取れた 楽天・価格.com の最安（Amazon は毎日取れていないので使わない）
  - 通常の実売 … 同じ販売元（楽天なら楽天、価格.comなら価格.com）の、60日前〜21日前の中央値（セール期間を混ぜないため直近3週間は外す）
  - 過去最安   … 編集部が調べたセール時最安値（プライムデー等）と、巡回履歴で2日以上続いた最安値のうち低い方
  - 割引率     … （通常の実売 − 今の価格）÷ 通常の実売
ランキングに載せる条件：販売中・割引率5%以上・過去最安の+3%以内・総合評価50点以上・価格の照合に問題がない。
価格データが古い（3日以上前）ときは判定を止め、ランキングを出さない。"""
import statistics as _st

SALE_PATH = 'sale'
# 時期ごとの見出し（期間外は「値下がりランキング」として常設）
SALE_SEASONS = [('11-20', '12-10', 'ブラックフライデー'), ('12-26', '01-07', '年末年始セール'), ('07-01', '07-20', 'プライムデー')]
MIN_DISC = 0.05      # 割引率の下限
NEAR_LOW = 1.03      # 過去最安の何倍までを「同水準」とみなすか
MIN_SCORE = 50       # 総合評価の下限
BASE_FROM, BASE_TO = 60, 21   # 通常実売を測る期間（何日前〜何日前）。長くしすぎると、とっくに値下げ済みの機種まで「大幅値下げ」に見えてしまう
MIN_BASE_DAYS = 20
UNSTABLE = 1.8       # 直近30日で 最高値÷最安値 がこれを超える販売元は、照合が揺れているとみなして使わない

_HIST = json.load(open(os.path.join(ROOT, 'data', 'price_history.json'), encoding='utf-8'))
_lr_path = os.path.join(ROOT, 'data', 'last_run.json')
_LR = json.load(open(_lr_path, encoding='utf-8')) if os.path.exists(_lr_path) else {}
CRAWL_DAY = _LR.get('date') or max((r['d'] for h in _HIST.values() for r in h), default=TODAY)
_cd = datetime.date.fromisoformat(CRAWL_DAY)
STALE = (datetime.date.fromisoformat(TODAY) - _cd).days >= 3
_b0 = (_cd - datetime.timedelta(days=BASE_FROM)).isoformat()
_b1 = (_cd - datetime.timedelta(days=BASE_TO)).isoformat()
_r30 = (_cd - datetime.timedelta(days=30)).isoformat()

def _season(day):
    md = day[5:]
    for a, b, name in SALE_SEASONS:
        if (a <= md <= b) if a <= b else (md >= a or md <= b):
            return name
    return None
SEASON = _season(CRAWL_DAY)

def _md(d):
    return f'{int(d[5:7])}月{int(d[8:10])}日'

# 楽天の照合先が他の機種と同じ商品になっている場合は、どちらの値段か分からないので使わない
_rk_owner = {}
for p in prods:
    u = (p.get('prices') or {}).get('rakuten_url')
    if u and (p.get('prices') or {}).get('rakuten'):
        _rk_owner.setdefault(u, []).append(p['_i'])

def _persistent_min(vals):
    """2日以上続けて出た値の最安（1日だけの取り違えを除く）"""
    best = None
    for a, b in zip(vals, vals[1:]):
        if a and b and a == b:
            best = a if best is None else min(best, a)
    return best

def sale_eval(p):
    h = _HIST.get(str(p['_i'])) or []
    today = next((r for r in h if r['d'] == CRAWL_DAY), None)
    if not today or p.get('discontinued') or p.get('provisional'):
        return None
    prior = [r for r in h if r['d'] < CRAWL_DAY]
    sale_low = p.get('sale_low_price')
    best, why_out = None, []
    for src, label in (('kakaku', '価格.com'), ('rakuten', '楽天')):
        t = today.get(src)
        if not t:
            continue
        if src == 'rakuten' and len(_rk_owner.get((p.get('prices') or {}).get('rakuten_url'), [])) > 1:
            why_out.append('楽天の照合先が他機種と同じ'); continue
        base_vals = [r[src] for r in h if _b0 <= r['d'] <= _b1 and r.get(src)]
        if len(base_vals) < MIN_BASE_DAYS:
            why_out.append(f'{label}の履歴が足りない'); continue
        r30 = [r[src] for r in h if r['d'] >= _r30 and r.get(src)]
        if r30 and max(r30) / min(r30) > UNSTABLE:
            why_out.append(f'{label}の価格が日によって大きく揺れている'); continue
        base = _st.median(base_vals)
        if (sale_low and t < sale_low * 0.75) or (not sale_low and t < base * 0.5):
            why_out.append(f'{label}の価格が安すぎて別商品の可能性'); continue
        if best is None or t < best['now']:
            best = dict(now=t, src=src, label=label, base=round(base), base_days=len(base_vals))
    if not best:
        return dict(ok=False, why=why_out) if why_out else None
    lows = [x for x in [sale_low] if x]
    for src in ('kakaku', 'rakuten'):
        m = _persistent_min([r.get(src) for r in prior])
        if m:
            lows.append(m)
    past_low = min(lows) if lows else None
    now = best['now']
    best.update(ok=True, disc=(best['base'] - now) / best['base'] if best['base'] else 0,
                past_low=past_low, vs_low=(now / past_low - 1) if past_low else None,
                list_disc=((p['price_jpy'] - now) / p['price_jpy']) if p.get('price_jpy') else None,
                ppw=round(now / p['capacity_wh'], 1) if p.get('capacity_wh') else None,
                url=(p.get('prices') or {}).get('kakaku_url' if best['src'] == 'kakaku' else 'rakuten_url'))
    return best

SALE_ALL, SALE_OUT = [], []
if not STALE:
    for p in LIVE:
        r = sale_eval(p)
        if not r:
            continue
        p['_sale'] = r
        if not r['ok']:
            SALE_OUT.append(p)
        else:
            SALE_ALL.append(p)
_disc = [p for p in SALE_ALL if p['_sale']['disc'] >= MIN_DISC]
SALE_BUY = sorted([p for p in _disc if p['_sale']['vs_low'] is not None and p['_sale']['vs_low'] <= NEAR_LOW - 1 and _score(p) >= MIN_SCORE],
                  key=lambda p: (-p['_sale']['disc'], p['_sale']['ppw'] or 9e9))
SALE_WAIT = sorted([p for p in _disc if p not in SALE_BUY and _score(p) >= MIN_SCORE],
                   key=lambda p: -p['_sale']['disc'])
SALE_LOWSCORE = sorted([p for p in _disc if _score(p) < MIN_SCORE and p['_sale']['vs_low'] is not None and p['_sale']['vs_low'] <= NEAR_LOW - 1],
                       key=lambda p: -p['_sale']['disc'])

def _pct(x):
    return f'{x * 100:.0f}%'

def _low_badge(s):
    v = s['vs_low']
    if v is None:
        return '<span class="sl">記録なし</span>'
    if v < -0.01:
        return '<span class="sl best">過去最安を更新</span>'
    if v <= NEAR_LOW - 1:
        return '<span class="sl eq">過去最安と同水準</span>'
    return f'<span class="sl hi">過去最安より +{v * 100:.0f}%</span>'

SALE_CSS = ('.page>main{min-width:0}.sbar{border:1.5px solid var(--accent);background:var(--accent-soft);border-radius:12px;padding:12px 16px;margin:0 0 14px;font-size:14px;line-height:1.7}'
            '.sbar b.t{font-size:15px}.sbar a.go{font-weight:700;white-space:nowrap}.sbar ol{margin:4px 0 2px;padding-left:1.4em}'
            '.fresh{border:1px solid var(--line2);border-radius:10px;padding:10px 14px;background:var(--surface2);font-size:13px;line-height:1.8;margin:10px 0 18px}'
            '.disc{font-weight:700;color:var(--price);font-family:var(--mono)}'
            '.sl{display:inline-block;font-size:11.5px;font-weight:700;border-radius:6px;padding:1px 7px;white-space:nowrap}'
            '.sl.best{background:#0E7C66;color:#fff}.sl.eq{background:var(--accent-soft);color:var(--accent-ink)}.sl.hi{background:var(--surface2);color:var(--ink2);border:1px solid var(--line2)}'
            '.tbl td.s{font-size:12px;color:var(--muted);white-space:nowrap}.strike{color:var(--muted);text-decoration:line-through}'
            '.rk .sp{background:none;padding:0;border-radius:0;line-height:1.75;font-size:13.5px}.rk .sp b{display:inline;font-size:15px;color:var(--price)}.rk .sp .sc{font-size:14px}'
            '.warn{border-left:4px solid var(--price);padding:8px 12px;background:var(--surface2);font-size:13.5px;line-height:1.8}')

def _sale_table(xs, start=1):
    rows = ''.join(
        f'<tr><td class="n">{start + k}</td><td><a href="{SITE}/p/{p["_slug"]}/">{_e(p["_fn"])}</a>'
        f'<div class="s" style="font-size:11.5px;color:var(--muted)">{_fmt(p.get("capacity_wh"))}Wh・総合評価{_score(p)}点</div></td>'
        f'<td class="n"><b>{_yen(s["now"])}</b><div style="font-size:11px;color:var(--muted)">{s["label"]}</div></td>'
        f'<td class="n"><span class="strike">{_yen(s["base"])}</span></td>'
        f'<td class="n"><span class="disc">−{_pct(s["disc"])}</span></td>'
        f'<td>{_low_badge(s)}<div style="font-size:11px;color:var(--muted)">過去最安 {_yen(s["past_low"])}</div></td>'
        f'<td class="n">{s["ppw"] or "—"}</td>'
        f'<td class="n" style="color:var(--muted)">{("−" + _pct(s["list_disc"])) if s.get("list_disc") and s["list_disc"] >= 0.01 else "—"}</td></tr>'
        for k, p in enumerate(xs) for s in [p['_sale']])
    return ('<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>順位</th><th>機種</th><th>今の価格</th><th>通常の実売</th>'
            '<th>割引率</th><th>過去最安と比べて</th><th>円/Wh</th><th>参考：定価比</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')

def _sale_card(n, p):
    s = p['_sale']
    t = p.get('tenno') or {}
    img = IMG.get(str(p['_i'])) or (p.get('prices') or {}).get('image')
    url = f"{SITE}/p/{p['_slug']}/"
    shop = (f'<a href="{_e(s["url"])}" rel="sponsored noopener" target="_blank">{s["label"]}で今の価格を確かめる</a>・' if s.get('url') else '')
    return (f'<div class="rk"><a href="{url}">' + (f'<img src="{img}" alt="{_e(p["_fn"])}" loading="lazy" width="96" height="96">' if img else '') +
            f'</a><div><div class="no">第{n}位・<span class="disc">通常の実売より −{_pct(s["disc"])}</span>・{_low_badge(s)}</div>'
            f'<h3><a href="{url}">{_e(p["_fn"])}</a></h3><div class="sp">{_e(spec_line(p))}</div>'
            f'<div class="sp">今 <b>{_yen(s["now"])}</b>（{s["label"]}・{_md(CRAWL_DAY)}朝）／通常の実売 {_yen(s["base"])}／過去最安 {_yen(s["past_low"])}／Wh単価 {s["ppw"]}円</div>'
            f'<div class="sp">総合評価 <span class="sc">{_score(p)}点</span>　{_e(t.get("verdict"))}</div>'
            f'<div class="sp">{shop}<a href="{url}">レビューと価格の推移を見る →</a></div></div></div>')

# セールごとの特設ページ（/sale/<slug>/）。失敗しても既存ページは作り続ける
EV_HUB_HTML = EV_TOP_HTML = ''
try:
    exec(open(os.path.join(ROOT, 'scripts', 'build_sale_events.py'), encoding='utf-8').read())
except Exception as _ev_err:
    import traceback
    traceback.print_exc()
    print('SALE EVENTS: 特設ページの生成に失敗（/sale/ は特設ページなしで続行）:', _ev_err)

# ---------- 主役枠「今回これ買っとけ！」 ----------
# 推しの選び方：「今が買い」の中から、過去最安と同じかそれ以下・総合評価60点以上で、割引率がいちばん大きい1機種。
# セット内容などを確かめきれていない機種は推しにしない（HERO_EXCLUDE に slug を書く。確かめたら外す）。
HERO_EXCLUDE = {
    'ecoflow-delta-pro-ultra',   # 楽天の当たり先が過去に揺れており、セット内容（バッテリー台数）未確認（2026-12-05）
}
HERO_MIN_SCORE = 60
_hc = [p for p in SALE_BUY if p['_slug'] not in HERO_EXCLUDE]
SALE_HERO = next((p for p in _hc if _score(p) >= HERO_MIN_SCORE and (p['_sale']['vs_low'] or 0) <= 0.001), None) or (_hc[0] if _hc else None)
HERO_RULE = (f'推しの選び方：「今が買い」の中から、過去最安と同じかそれより安く、総合評価{HERO_MIN_SCORE}点以上で、'
             'いつもの売値からの割引率がいちばん大きい機種を選んでいます（セット内容などを確かめきれていない機種は選びません）。')

HERO_CSS = (
 '.hero{position:relative;border:2.5px solid #E2531F;border-radius:18px;background:linear-gradient(135deg,#FFF4EC 0%,#FFFFFF 55%,#FFF8E6 100%);'
 'padding:0;margin:6px 0 18px;overflow:hidden;box-shadow:0 10px 30px -14px rgba(226,83,31,.45);color:#16191B}'
 '.hero .hrib{display:flex;align-items:center;gap:10px;background:linear-gradient(90deg,#E2531F,#F08A24);color:#fff;padding:9px 18px;'
 'font-weight:800;font-size:20px;letter-spacing:.02em}.hero .hrib small{font-size:12px;font-weight:600;opacity:.92;margin-left:auto}'
 '.hero .hin{display:grid;grid-template-columns:260px 1fr;grid-template-areas:"ph inf" "ph mob";column-gap:24px;row-gap:4px;padding:20px 22px 20px;align-items:start}'
 '.hero .hph{grid-area:ph;align-self:center}.hero .hinf{grid-area:inf}.hero .hmob{grid-area:mob}'
 '.hero .hph{position:relative;background:#fff;border-radius:14px;border:1px solid #F1D9C9;aspect-ratio:1/1;display:grid;place-items:center}'
 '.hero .hph img{width:88%;height:88%;object-fit:contain}'
 '.hero .hoff{position:absolute;top:-10px;right:-10px;width:92px;height:92px;border-radius:50%;background:#C8331A;color:#fff;display:grid;place-items:center;'
 'text-align:center;line-height:1;font-weight:800;box-shadow:0 6px 14px -6px rgba(0,0,0,.45);transform:rotate(8deg)}'
 '.hero .hoff b{font-size:30px;font-family:var(--mono);letter-spacing:-.04em}.hero .hoff span{display:block;font-size:10.5px;margin-top:3px}'
 '.hero h2.hnm{font-size:26px;margin:0 0 4px;padding:0;border:0;line-height:1.25}.hero h2.hnm a{color:inherit;text-decoration:none}'
 '.hero .hspc{font-size:13px;color:#4C5459;margin:0 0 10px}'
 '.hero .hpr{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin:0 0 6px}'
 '.hero .hpr .hnow{font-family:var(--mono);font-size:44px;font-weight:700;color:#C8331A;letter-spacing:-.03em;line-height:1}'
 '.hero .hpr .hnow small{font-size:22px;margin-right:2px}.hero .hpr .hwas{font-size:14px;color:#7C858B}.hero .hpr .hwas s{font-family:var(--mono)}'
 '.hero .hbdg{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 10px}.hero .hbdg span{font-size:12.5px;font-weight:700;border-radius:999px;padding:4px 11px}'
 '.hero .hbdg .hg{background:#0E7C66;color:#fff}.hero .hbdg .hw{background:#fff;color:#0A5A4A;border:1.5px solid #0E7C66}.hero .hbdg .ho{background:#FFE7D6;color:#A63A12}'
 '.hero .hbar{margin:6px 0 10px;font-size:11.5px;color:#4C5459}.hero .hbar .htr{position:relative;height:12px;border-radius:6px;background:#E4E7E9;margin:4px 0 3px}'
 '.hero .hbar .hfl{position:absolute;left:0;top:0;bottom:0;border-radius:6px;background:linear-gradient(90deg,#F08A24,#C8331A)}'
 '.hero .hbar .hlg{display:flex;justify-content:space-between}'
 '.hero .hwhy{font-size:14.5px;line-height:1.75;margin:4px 0 12px}.hero .hwhy b{color:#C8331A}'
 '.hero .hcta{display:flex;flex-wrap:wrap;gap:10px}.hero .hcta a{flex:1 1 200px;text-align:center;border-radius:12px;padding:13px 14px;font-weight:800;font-size:15px;text-decoration:none}'
 '.hero .hcta .hb1{background:#C8331A;color:#fff;box-shadow:0 6px 14px -8px rgba(200,51,26,.9)}.hero .hcta .hb2{background:#fff;color:#16191B;border:1.5px solid #CBD1D5}'
 '.hero .hft{font-size:11.5px;color:#7C858B;margin:10px 0 0;line-height:1.6}'
 '@media(max-width:640px){.hero .hrib{font-size:17px;padding:8px 14px}.hero .hrib small{display:none}'
 '.hero .hin{grid-template-columns:118px 1fr;grid-template-areas:"ph inf" "mob mob";column-gap:12px;row-gap:6px;padding:12px 12px 14px}.hero .hph{align-self:start}.hero .hoff{width:62px;height:62px;top:-8px;right:-8px}.hero .hoff b{font-size:19px}.hero .hoff span{font-size:8.5px}'
 '.hero h2.hnm{font-size:19px}.hero .hspc{font-size:11.5px;margin-bottom:6px}.hero .hpr .hnow{font-size:32px}.hero .hpr .hnow small{font-size:17px}'
 '.hero .hbdg{margin:6px 0}.hero .hbdg span{font-size:11px;padding:3px 8px}.hero .hwhy{font-size:13.5px;margin:2px 0 10px}.hero .hbar{display:none}'
 '.hero .hcta a{padding:12px 10px;font-size:14px}}'
 '@media(min-width:641px){.hero.cp .hin{grid-template-columns:170px 1fr}.hero.cp h2.hnm{font-size:21px}.hero.cp .hpr .hnow{font-size:36px}.hero.cp .hoff{width:74px;height:74px}.hero.cp .hoff b{font-size:23px}}'
 '.art h1.sh{font-size:24px}@media(max-width:640px){.art h1.sh{font-size:19px;margin:2px 0 6px}}')

def _hero(p, compact=False):
    s = p['_sale']
    t = p.get('tenno') or {}
    img = IMG.get(str(p['_i'])) or (p.get('prices') or {}).get('image')
    url = f"{SITE}/p/{p['_slug']}/"
    v = s['vs_low'] or 0
    low_txt = '過去最安を更新' if v < -0.01 else ('過去最安と同じ値段' if abs(v) <= 0.001 else f'過去最安とほぼ同じ（+{v * 100:.1f}%）')
    why = (f'いつもの売値 {_yen(s["base"])} より<b>{_pct(s["disc"])}安く</b>、過去のセール最安値 {_yen(s["past_low"])} と'
           + ('<b>同じ値段</b>' if abs(v) <= 0.001 else ('<b>より安い</b>' if v < 0 else '<b>ほぼ同じ</b>')) + 'です。'
           + (f'{_e(t["best_for"])}に。' if t.get('best_for') else ''))
    fill = max(5, min(100, round(s['now'] / s['base'] * 100)))
    shop = (f'<a class="hb1" href="{_e(s["url"])}" rel="sponsored noopener" target="_blank">{s["label"]}で今の価格を見る →</a>' if s.get('url') else
            f'<a class="hb1" href="{url}">価格を見る →</a>')
    lead = f'<a class="hb2" href="{SITE}/{SALE_PATH}/">割引率ランキングを全部見る（{len(SALE_BUY)}機種）</a>' if compact else f'<a class="hb2" href="{url}">レビューと価格の推移を見る</a>'
    return (f'<section class="hero{" cp" if compact else ""}" aria-label="今回これ買っとけ"><div class="hrib">今回これ買っとけ！<small>{_e(SEASON or "値下がり")}の推し・{_md(CRAWL_DAY)}朝の価格で判定</small></div>'
            f'<div class="hin"><a class="hph" href="{url}">' + (f'<img src="{img}" alt="{_e(p["_fn"])}" width="240" height="240">' if img else
            f'<b style="font-size:28px">{_fmt(p.get("capacity_wh"))}Wh</b>') +
            f'<span class="hoff"><b>−{_pct(s["disc"])}</b><span>いつもの<br>売値より</span></span></a>'
            f'<div class="hinf"><h2 class="hnm"><a href="{url}">{_e(p["_fn"])}</a></h2><div class="hspc">{_e(spec_line(p))}</div>'
            f'<div class="hpr"><span class="hnow"><small>¥</small>{_fmt(s["now"])}</span><span class="hwas">いつもは <s>{_yen(s["base"])}</s></span></div>'
            f'<div class="hbdg"><span class="hg">{low_txt}</span><span class="hw">総合評価 {_score(p)}点</span><span class="ho">{s["ppw"]}円/Wh</span></div></div>'
            f'<div class="hmob">'
            f'<div class="hbar"><div class="hlg"><span>今 {_yen(s["now"])}</span><span>いつもの売値 {_yen(s["base"])}</span></div>'
            f'<div class="htr"><div class="hfl" style="width:{fill}%"></div></div></div>'
            f'<p class="hwhy">{why}</p><div class="hcta">{shop}{lead}</div>'
            f'<p class="hft">{s["label"]}の価格・{CRAWL_DAY[:4]}年{_md(CRAWL_DAY)} 朝6時ごろ取得。セール価格は変わることがあります。買う前に販売ページでご確認ください。'
            + ('' if compact else f'<br>{HERO_RULE}') + '</p></div></div></section>')

_sale_name = SEASON or '今週'
SALE_H1 = f'{SEASON}　ポータブル電源 割引率ランキング（本当に安い順）' if SEASON else 'ポータブル電源 値下がりランキング（本当に安い順）'
_surl = f'{SITE}/{SALE_PATH}/'
_scr = [('ポタ電カタログ', f'{SITE}/'), ('割引率ランキング', _surl)]
_n_checked = len(SALE_ALL)
_fresh = (f'<div class="fresh"><b>価格を取った日時：{CRAWL_DAY[:4]}年{_md(CRAWL_DAY)} 朝6時ごろ（日本時間）</b>・毎朝自動で更新<br>'
          f'使った価格：楽天市場と価格.comの最安値（Amazonの価格はこのランキングには使っていません）。'
          f'セール価格は時間や在庫で変わります。買う前に必ず販売ページで今の価格をご確認ください。</div>')
if STALE:
    _sbody = (crumbs_html(_scr) + f'<article class="art"><h1>{_e(SALE_H1)}</h1>'
              f'<p class="warn">価格データの更新が止まっているため（最後に取れたのは{_md(CRAWL_DAY)}）、いまは割引率ランキングを出していません。更新が戻ると自動で再開します。</p>' + EV_HUB_HTML + '</article>')
else:
    _how = ('<h2>このランキングの決め方</h2><ul>'
            '<li><b>「〇%OFF」の基準は定価ではなく「いつもの売値」</b>：セールの「〇%OFF」は、ふだん誰も払っていない定価から計算されていることがよくあります。'
            f'このページでは、毎朝取っている楽天・価格.comの価格の記録から、<b>セールが始まる前（{_md(_b0)}〜{_md(_b1)}）のいつもの売値（中央値）</b>を出し、今の価格がそこから何%下がったかで並べています。</li>'
            '<li><b>過去最安と比べる</b>：プライムデーなど過去のセールで一番安かった値段（編集部の調べ）と、毎日の記録の最安値のうち低い方を「過去最安」として、今がそれと同じか下回っているかを見ています。'
            f'過去最安より{int((NEAR_LOW - 1) * 100)}%以上高いものは「待ってもいい」側に分けました。</li>'
            f'<li><b>載せる条件</b>：販売中・いつもの売値より{int(MIN_DISC * 100)}%以上安い・過去最安の+{int((NEAR_LOW - 1) * 100)}%以内・総合評価{MIN_SCORE}点以上。'
            '楽天の検索結果が別の商品とまぎれている疑いがある機種（他機種と同じ商品に当たっている、日によって値段が大きく揺れる、安すぎる）は外しています。</li>'
            '<li><b>円/Wh</b>：今の価格 ÷ 容量。1Whあたりいくらか、容量の違う機種どうしで比べるための目安です。</li></ul>')
    _top_txt = ''
    if SALE_BUY:
        p0 = SALE_BUY[0]
        _top_txt = (f'いちばんの推しは<b>{_e(SALE_HERO["_fn"])}</b>（いつもの売値より{_pct(SALE_HERO["_sale"]["disc"])}安く、過去最安と同水準）です。'
                    if SALE_HERO else '')
    _sbody = (crumbs_html(_scr) + '<article class="art">'
              f'<h1 class="sh">{_e(SALE_H1)}</h1>' + (_hero(SALE_HERO) if SALE_HERO else '') +
              f'<div class="upd">最終更新：{TODAY}・ポタ電カタログ編集部</div>' + _fresh + (f'<div class="sbar">{EV_TOP_HTML}<a class="go" href="#sale-events">セールごとの特設ページ・次の予定 ↓</a></div>' if EV_TOP_HTML else '') +
              f'<p>{_e(_sale_name)}の「〇%OFF」をそのまま信じず、<b>ふだんの実売価格と過去のセール最安値</b>を物差しにして、本当に今が買いどきのポータブル電源だけを並べました。'
              f'掲載{N}機種のうち、毎日の価格記録がそろっている販売中の{_n_checked}機種をチェックし、条件を満たしたのは<b>{len(SALE_BUY)}機種</b>です。{_top_txt}</p>'
              + (f'<h2>今が買い：割引率ランキング（{len(SALE_BUY)}機種）</h2>{_sale_table(SALE_BUY)}' if SALE_BUY else
                 '<h2>今が買い：割引率ランキング</h2><p>今朝の価格では、条件を満たす機種はありませんでした。</p>')
              + EV_HUB_HTML + _how
              + (f'<h2>そのほかの「今が買い」</h2>' + ''.join(_sale_card(i + 1, p) for i, p in enumerate(SALE_BUY[:10]) if p is not SALE_HERO)
                 if [p for p in SALE_BUY[:10] if p is not SALE_HERO] else '')
              + (f'<h2>値下がりしているけれど、過去にもっと安かった機種（{len(SALE_WAIT)}機種）</h2>'
                 '<p>いつもの売値よりは安いものの、過去のセールではさらに安く買えた機種です。急ぎでなければ、次のセールを待つ手もあります。</p>'
                 + _sale_table(SALE_WAIT[:15]) if SALE_WAIT else '')
              + (f'<h2>安いけれど、総合評価が{MIN_SCORE}点未満の機種</h2><p>値段は過去最安水準ですが、レビューの不具合報告などで評価が低いため、ランキングからは外しました：'
                 + '、'.join(f'<a href="{SITE}/p/{p["_slug"]}/">{_e(p["_fn"])}</a>（−{_pct(p["_sale"]["disc"])}・{_score(p)}点）' for p in SALE_LOWSCORE) + '</p>' if SALE_LOWSCORE else '')
              + '<h2>「参考：定価比」について</h2><p>表の右端は、メーカーの定価から見た値下がり率です。多くの機種で、定価比のほうが実売比よりずっと大きく見えます。'
              'セールの「〇%OFF」表示はこちらの数字に近いことが多いので、割引率の大きさだけで決めず、いつもの売値と過去最安を見比べるのがおすすめです。</p>'
              f'<div class="rel"><h2>用途別ランキング</h2>{guide_nav()}</div>'
              f'<p><a class="btn" href="{SITE}/">全{N}機種を条件で絞り込んで比較する →</a>　<a href="{SITE}/policy/">採点と掲載の方針</a></p></article>')
_stitle = (f'{SALE_H1}【{CRAWL_DAY[:4]}年{_md(CRAWL_DAY)}更新】｜ポタ電カタログ')
_sdesc = (f'{_sale_name}のポータブル電源を、定価ではなく「いつもの実売価格」と「過去のセール最安値」で比べた割引率ランキング。'
          f'楽天・価格.comの価格を毎朝記録し、本当に今が買いどきの{len(SALE_BUY)}機種を円/Wh・総合評価つきで紹介。')[:158]
_slds = [crumbs_ld(_scr)]
if SALE_BUY:
    _slds.append({"@context": "https://schema.org", "@type": "ItemList", "name": SALE_H1, "numberOfItems": len(SALE_BUY),
                  "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": p['_fn'], "url": f"{SITE}/p/{p['_slug']}/"}
                                      for i, p in enumerate(SALE_BUY)]})
os.makedirs(os.path.join(ROOT, 'docs', SALE_PATH), exist_ok=True)
open(os.path.join(ROOT, 'docs', SALE_PATH, 'index.html'), 'w', encoding='utf-8').write(
    page(_stitle, _sdesc, _surl, f'<style>{SALE_CSS}{HERO_CSS}</style>' + _sbody, _slds))
new_urls.append((_surl, CRAWL_DAY))

# トップに出す告知（推し1機種を主役枠で＋ほかの今が買い）
if not STALE and SALE_BUY:
    _others = [p for p in SALE_BUY if p is not SALE_HERO][:3]
    SALE_TOP_BOX = (f'<style>{SALE_CSS}{HERO_CSS}</style>' + (_hero(SALE_HERO, compact=True) if SALE_HERO else '') +
                    (('<div class="sbar" style="margin-top:-6px">' + EV_TOP_HTML + ('<b class="t" style="display:block;margin-top:8px">ほかの「今が買い」</b>'
                      f'　<span style="color:var(--ink2);font-size:12.5px">いつもの実売価格と過去最安で判定（{_md(CRAWL_DAY)}朝の楽天・価格.com価格）</span><ol>' +
                      ''.join(f'<li><a href="{SITE}/p/{p["_slug"]}/">{_e(p["_fn"])}</a> <span class="disc">−{_pct(p["_sale"]["disc"])}</span> '
                              f'{_yen(p["_sale"]["now"])}（{p["_sale"]["ppw"]}円/Wh）</li>' for p in _others) + '</ol>' if _others else '') +
                      f'<a class="go" href="{_surl}">割引率ランキングを全部見る（{len(SALE_BUY)}機種） →</a></div>') if (_others or EV_TOP_HTML) else ''))
elif EV_TOP_HTML:
    SALE_TOP_BOX = f'<style>{SALE_CSS}</style><div class="sbar">{EV_TOP_HTML}<a class="go" href="{_surl}">セール情報と割引率ランキングを見る →</a></div>'
else:
    SALE_TOP_BOX = ''
print(f'SALE: 価格{CRAWL_DAY} 判定{_n_checked}機種 / 今が買い{len(SALE_BUY)} / 待ってもいい{len(SALE_WAIT)} / 照合除外{len(SALE_OUT)}' + (' ※データが古いので停止' if STALE else ''))
