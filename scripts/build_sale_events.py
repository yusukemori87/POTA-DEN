"""セールごとの特設ページ（/sale/<slug>/）を作る。build_sale.py の途中から exec で呼ばれ、そのグローバル変数を使う。

data/sale_events.json のセール予定を読み、ビルドした時刻（日本時間）で表示を自動で切り替える。
  - 予告    … 次の回の開始 preview_days 日前から開始まで：いつから（確定／見込み）・前回いくらまで下がったか
  - 開催中  … 期間中：今朝の価格での割引率ランキング（楽天のセールは楽天の価格、メーカーのセールはそのブランドの機種だけ）
  - 終了    … 終わってから次の予告まで：前回の結果のまとめ・次回の見込み時期
URL は毎年同じ（年を入れない）。回が終わったら runs に次の回を足すだけでよい（見込みのまま入れておけば、発表されたら日付を直す）。

Amazon のセールについて：Amazon の価格は PA-API 未接続で毎日は取れておらず、規約上も表示できないので出さない。
代わりに「同じ時期の楽天・価格.comの値下がり」と「編集部が記録した過去のセール価格（メーカー発表・報道）」で見せ、
Amazon の今の価格は販売ページへのリンクで確かめてもらう。ページにもそのことを書く。"""

_EV = json.load(open(os.path.join(ROOT, 'data', 'sale_events.json'), encoding='utf-8'))
EV_PREVIEW_DAYS = int(_EV.get('preview_days') or 21)
EV_BASE_FROM, EV_BASE_TO = 60, 15     # 通常の実売：その回の開始の何日前〜何日前の中央値（直前の値下げを混ぜない）
EV_MIN_BASE_DAYS = 15
# 動作確認用：SALE_NOW=2027-01-04T06:30 のように与えると、その時刻として組み立てる
_now_env = os.environ.get('SALE_NOW')
EV_NOW = (datetime.datetime.fromisoformat(_now_env) if _now_env else datetime.datetime.now(JST).replace(tzinfo=None, second=0, microsecond=0))
EV_TODAY = EV_NOW.date().isoformat()
_SHOP_LABEL = {'amazon': 'Amazon', 'rakuten': '楽天市場', 'maker': 'メーカー公式'}
_WD = '月火水木金土日'

def _dt(s):
    return datetime.datetime.fromisoformat(s)

def _when(dt, with_time=True):
    s = f'{dt.year}年{dt.month}月{dt.day}日（{_WD[dt.weekday()]}）'
    if with_time and not (dt.hour == 0 and dt.minute == 0):
        s += f'{dt.hour}時' + (f'{dt.minute:02d}分' if dt.minute else '')
    return s

def _span(r):
    a, b = _dt(r['start']), _dt(r['end'])
    bs = f'{b.year}年{b.month}月{b.day}日（{_WD[b.weekday()]}）{b.hour}時{b.minute:02d}分'
    if a.year == b.year:
        bs = bs[5:]
    return f'{_when(a)}〜{bs}'

def _short_span(r):
    a, b = _dt(r['start']), _dt(r['end'])
    return f'{a.month}/{a.day}〜{b.month}/{b.day}'

def _status_badge(r):
    st = r.get('status')
    if st == '見込み':
        return '<span class="sl hi">見込み（未発表）</span>'
    if st == '確定':
        return '<span class="sl eq">確定</span>'
    return '<span class="sl hi">実績</span>'

def _snap_days(r, upto):
    """その回の期間に入っている、毎朝6時の価格の日付（upto 以前）"""
    a, b = _dt(r['start']), _dt(r['end'])
    d = a.date() - datetime.timedelta(days=1)
    out = []
    while d <= b.date():
        t = datetime.datetime.combine(d, datetime.time(6, 0))
        if a <= t <= b and d.isoformat() <= upto:
            out.append(d.isoformat())
        d += datetime.timedelta(days=1)
    return out

def _src_word(ev):
    return '楽天' if ev['shop'] == 'rakuten' else '楽天・価格.com'

def _srcs(ev):
    if ev['shop'] == 'rakuten':
        return (('rakuten', '楽天'),)
    return (('kakaku', '価格.com'), ('rakuten', '楽天'))

def _targets(ev):
    xs = LIVE
    if ev['shop'] == 'maker':
        xs = [p for p in xs if p['brand'] == ev.get('brand')]
    return [p for p in xs if not p.get('provisional')]

def ev_eval(p, ev, r, days):
    """その回の期間（days の朝の価格）で、通常の実売からどれだけ下がったか"""
    h = _HIST.get(str(p['_i'])) or []
    if not h or not days:
        return None
    byd = {x['d']: x for x in h}
    st = _dt(r['start']).date()
    b0 = (st - datetime.timedelta(days=EV_BASE_FROM)).isoformat()
    b1 = (st - datetime.timedelta(days=EV_BASE_TO)).isoformat()
    last = days[-1]
    p0 = (st - datetime.timedelta(days=7)).isoformat()
    p1 = (st - datetime.timedelta(days=1)).isoformat()
    sale_low = p.get('sale_low_price')
    best = None
    for src, label in _srcs(ev):
        if src == 'rakuten' and len(_rk_owner.get((p.get('prices') or {}).get('rakuten_url'), [])) > 1:
            continue
        base_vals = [x[src] for x in h if b0 <= x['d'] <= b1 and x.get(src)]
        if len(base_vals) < EV_MIN_BASE_DAYS:
            continue
        # 測る期間（いつもの売値〜セール中）で値段が大きく揺れる販売元は、別の商品とまぎれている疑いがあるので使わない
        w = [x[src] for x in h if b0 <= x['d'] <= last and x.get(src)]
        if w and max(w) / min(w) > UNSTABLE:
            continue
        base = _st.median(base_vals)
        # セール直前（開始前7日間）にもう下がっていた分は、このセールの値下げとして数えない
        pre = [x[src] for x in h if p0 <= x['d'] <= p1 and x.get(src)]
        if len(pre) >= 3:
            base = min(base, _st.median(pre))
        vals = [(byd[d][src], d) for d in days if d in byd and byd[d].get(src)]
        vals = [(v, d) for v, d in vals if not ((sale_low and v < sale_low * 0.75) or (not sale_low and v < base * 0.5))]
        if not vals:
            continue
        v, d = min(vals)
        if best is None or v < best['now']:
            best = dict(now=v, day=d, src=src, label=label, base=round(base))
    if not best:
        return None
    lows = [x for x in [sale_low] if x]
    for src, _l in _srcs(ev):
        m = _persistent_min([x.get(src) for x in h if x['d'] < days[0]])
        if m:
            lows.append(m)
    past_low = min(lows) if lows else None
    now = best['now']
    best.update(disc=(best['base'] - now) / best['base'] if best['base'] else 0, past_low=past_low,
                vs_low=(now / past_low - 1) if past_low else None,
                ppw=round(now / p['capacity_wh'], 1) if p.get('capacity_wh') else None,
                url=(p.get('prices') or {}).get('kakaku_url' if best['src'] == 'kakaku' else 'rakuten_url'))
    return best

def ev_rank(ev, r, days):
    out = []
    for p in _targets(ev):
        s = ev_eval(p, ev, r, days)
        if s and s['disc'] >= MIN_DISC and _score(p) >= MIN_SCORE:
            out.append((p, s))
    out.sort(key=lambda t: (-t[1]['disc'], t[1]['ppw'] or 9e9))
    return out

def _amz(p):
    a = p.get('amazon_asin')
    return f'https://www.amazon.co.jp/dp/{a}?tag={AMAZON_TAG}' if a else None

def _ev_table(rows, ev, live):
    head = ('<th>順位</th><th>機種</th><th>' + ('今の価格' if live else '期間中の最安') + '</th><th>通常の実売</th><th>割引率</th>'
            + ('<th>過去最安と比べて</th>' if live else '') + '<th>円/Wh</th>' + ('<th>Amazon</th>' if ev['shop'] in ('amazon', 'maker') else ''))
    body = ''
    for k, (p, s) in enumerate(rows):
        shop = (f'<a href="{_e(s["url"])}" rel="sponsored noopener" target="_blank">{s["label"]}</a>' if s.get('url') else s['label'])
        when = '' if live else f'・{int(s["day"][5:7])}/{int(s["day"][8:10])}朝'
        amz = _amz(p)
        body += (f'<tr><td class="n">{k + 1}</td><td><a href="{SITE}/p/{p["_slug"]}/">{_e(p["_fn"])}</a>'
                 f'<div style="font-size:11.5px;color:var(--muted)">{_fmt(p.get("capacity_wh"))}Wh・総合評価{_score(p)}点</div></td>'
                 f'<td class="n"><b>{_yen(s["now"])}</b><div style="font-size:11px;color:var(--muted)">{shop}{when}</div></td>'
                 f'<td class="n"><span class="strike">{_yen(s["base"])}</span></td><td class="n"><span class="disc">−{_pct(s["disc"])}</span></td>'
                 + (f'<td>{_low_badge(s)}<div style="font-size:11px;color:var(--muted)">過去最安 {_yen(s["past_low"])}</div></td>' if live else '')
                 + f'<td class="n">{s["ppw"] or "—"}</td>'
                 + ((f'<td><a href="{_e(amz)}" rel="sponsored nofollow noopener" target="_blank">価格を見る</a></td>' if amz else '<td>—</td>')
                    if ev['shop'] in ('amazon', 'maker') else '') + '</tr>')
    return f'<div style="overflow-x:auto"><table class="tbl"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'

_seg_split = re.compile(r'\s+/\s+|\s*[／。;；]\s*')
_SALE_WORDS = ('セール', 'SALE', 'BF', 'ブラックフライデー', 'プライムデー', '初売り', '感謝祭')
_NOT_SALE = ('割引なし', '売り切れ', '終売', '定価のみ', '現在最安')
_yen_re = re.compile(r'¥\s?([\d,]{4,})')
def ev_notes(ev):
    """機種データのセール価格メモ（編集部調べ）から、このセールに関係する回の価格を拾う"""
    keys = ev.get('note_keys') or []
    out = []
    for p in _targets(ev):
        n = p.get('sale_low_note') or ''
        hit = None
        for sg in _seg_split.split(n):
            if not any(k in sg for k in keys) or not any(w in sg for w in _SALE_WORDS) or any(w in sg for w in _NOT_SALE):
                continue
            if ev['shop'] == 'rakuten' and '楽天' not in sg:
                continue
            k0 = min(sg.find(k) for k in keys if k in sg)
            m = _yen_re.search(sg, k0) or _yen_re.search(sg)
            if m:
                hit = (int(m.group(1).replace(',', '')), sg.strip()[:90])
                break
        if hit:
            out.append((p, hit[0], hit[1]))
    out.sort(key=lambda t: -_score(t[0]))
    return out

def _notes_html(ev, xs):
    if not xs:
        return ''
    rows = ''.join(f'<tr><td><a href="{SITE}/p/{p["_slug"]}/">{_e(p["_fn"])}</a></td><td class="n">{_yen(v)}</td>'
                   f'<td style="font-size:12px;color:var(--ink2)">{_e(seg)}</td></tr>' for p, v, seg in xs[:20])
    return ('<h2>編集部が記録した過去のセール価格</h2>'
            '<p>メーカーの発表（PR TIMES など）や価格.comの価格推移、報道から編集部が調べた、過去のセールでの価格です。'
            '<b>今の価格ではありません。</b>次のセールでこのあたりまで下がるかどうかの目安にしてください。</p>'
            '<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>機種</th><th>そのときの価格</th><th>記録（いつ・どこで・出典）</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')

def _shift_year(s, same_date):
    d = _dt(s)
    if same_date:
        try:
            return d.replace(year=d.year + 1).strftime('%Y-%m-%dT%H:%M')
        except ValueError:
            return (d + datetime.timedelta(days=365)).strftime('%Y-%m-%dT%H:%M')
    return (d + datetime.timedelta(days=364)).strftime('%Y-%m-%dT%H:%M')   # 同じ曜日の並びで1年後

def _project_runs(ev):
    """先の予定がデータに無くなったら、直近1年分の回を1年ずらして「見込み」として自動で足す（人が触らなくても予告が続くように）"""
    runs = list(ev['runs'])
    same = ev.get('date_rule') == 'same_date'
    for _ in range(5):
        if any(_dt(r['start']) > EV_NOW for r in runs):
            break
        last = max(_dt(r['start']) for r in runs)
        for r in [r for r in runs if _dt(r['start']) > last - datetime.timedelta(days=360)]:
            runs.append(dict(start=_shift_year(r['start'], same), end=_shift_year(r['end'], same), status='見込み', label=r.get('label'),
                             source='前の年と同じ時期からの推定（発表されしだい直します）'))
    ev['runs'] = runs

def _ev_phase(ev):
    runs = sorted(ev['runs'], key=lambda r: r['start'])
    cur = next((r for r in runs if _dt(r['start']) <= EV_NOW <= _dt(r['end'])), None)
    nxt = next((r for r in runs if _dt(r['start']) > EV_NOW), None)
    prev = next((r for r in reversed(runs) if _dt(r['end']) < EV_NOW), None)
    if cur:
        return 'live', cur, nxt, prev, _dt(cur['start']).date().isoformat()
    if nxt and EV_NOW >= _dt(nxt['start']) - datetime.timedelta(days=EV_PREVIEW_DAYS):
        return 'preview', None, nxt, prev, (_dt(nxt['start']) - datetime.timedelta(days=EV_PREVIEW_DAYS)).date().isoformat()
    since = (_dt(prev['end']) + datetime.timedelta(minutes=1)).date().isoformat() if prev else EV_TODAY
    return 'ended', None, nxt, prev, min(since, EV_TODAY)

def _run_name(ev, r):
    return f'{ev["name"]}{_dt(r["start"]).year}' + (f'・{r["label"]}' if r.get('label') else '')

_HIST_START = min((v[0]['d'] for v in _HIST.values() if v), default=CRAWL_DAY)
def _has_base(r):
    """その回の前に、いつもの売値を測れるだけの価格記録があるか"""
    st = _dt(r['start']).date()
    b0 = max(st - datetime.timedelta(days=EV_BASE_FROM), datetime.date.fromisoformat(_HIST_START))
    return (st - datetime.timedelta(days=EV_BASE_TO) - b0).days + 1 >= EV_MIN_BASE_DAYS

def _prev_result(ev, prev):
    """前回の結果（毎朝の価格記録がある回だけ）"""
    if not prev:
        return False, []
    days = _snap_days(prev, CRAWL_DAY)
    if not days or not _has_base(prev):
        return False, []
    return True, ev_rank(ev, prev, days)

_EV_AMZ_NOTE = ('<div class="fresh"><b>Amazonの価格はこのページに出していません。</b>'
                'Amazonの価格は毎日の自動取得ができておらず（Amazonの公式の仕組みで価格を取る許可がまだ無いため）、規約上も載せられないためです。'
                'かわりに、<b>同じ時期の楽天・価格.comでどれだけ値下がりしたか</b>と、<b>編集部が記録した過去のセール価格</b>を並べています。'
                'Amazonのセール価格は、表の「価格を見る」から販売ページで確かめてください。'
                'Amazonのセールのあいだは、楽天や価格.comの各ショップも値下げで対抗することが多く、同じくらい安くなっていることもあります。</div>')

def _ev_scope(ev):
    if ev['shop'] == 'rakuten':
        return '楽天市場の価格（楽天のAPIで毎朝取得した、その機種の最安値）'
    if ev['shop'] == 'maker':
        return (f'{_e(ev["brand"])}の機種の、楽天市場・価格.comの価格（毎朝取得）。'
                '公式ストアの価格は毎日は取っていないため、公式ショップを含む楽天と価格.comの最安値で値下がりを見ています')
    return '楽天市場・価格.comの価格（毎朝取得した最安値。Amazonの価格は使っていません）'

EV_PAGES = []   # (ev, phase, run, url)
EV_CSS = ('.evh{border:1.5px solid var(--accent);background:var(--accent-soft);border-radius:12px;padding:12px 16px;margin:0 0 14px;font-size:14px;line-height:1.8}'
          '.evh b.big{font-size:16px}.evl{list-style:none;padding:0;margin:6px 0}.evl li{padding:6px 0;border-bottom:1px dashed var(--line);font-size:14px;line-height:1.7}'
          '.evl li:last-child{border-bottom:0}.evl .m{font-size:12px;color:var(--muted)}.evnote{display:none}')

def _ev_js(phase, r):
    """ページを作ってから翌朝の更新までの間に、開始・終了の時刻を過ぎたら一言出す"""
    if phase == 'live':
        t, msg = _dt(r['end']), 'このセールは終了しました。ページの中身は翌朝6時ごろに「結果のまとめ」へ自動で切り替わります。'
    else:
        t, msg = _dt(r['start']), 'セールが始まりました。割引率ランキングは翌朝6時ごろの価格で自動で出ます。'
    return (f'<p class="warn evnote" id="evnote">{msg}</p><script>(function(){{var t=Date.parse("{t.isoformat()}:00+09:00");'
            'if(Date.now()>t){var n=document.getElementById("evnote");if(n)n.style.display="block";}})();</script>')

def build_event(ev):
    phase, cur, nxt, prev, since = _ev_phase(ev)
    url = f'{SITE}/{SALE_PATH}/{ev["slug"]}/'
    name = ev['name']
    shop = _SHOP_LABEL[ev['shop']]
    crumbs = [('ポタ電カタログ', f'{SITE}/'), ('割引率ランキング', f'{SITE}/{SALE_PATH}/'), (name, url)]
    ld = [crumbs_ld(crumbs)]
    notes = ev_notes(ev)
    sched = ''.join(f'<li>{_e(_run_name(ev, r))}：{_span(r)} {_status_badge(r)}<div class="m">根拠：{_e(r.get("source"))}</div></li>'
                    for r in sorted(ev['runs'], key=lambda r: r['start']) if _dt(r['end']) >= EV_NOW - datetime.timedelta(days=200))
    sched_html = f'<h2>{_e(name)}の日程</h2><ul class="evl">{sched}</ul><p style="font-size:13px;color:var(--muted)">「見込み」は未発表で、過去の開催パターンからの推定です。発表されしだい日付を直します。いつもの時期：{_e(ev.get("season"))}。</p>'
    rows, body, h1, title, desc = [], '', '', '', ''
    if phase == 'live':
        yr = _dt(cur['start']).year
        end = _dt(cur['end'])
        live_days = [CRAWL_DAY] if CRAWL_DAY in _snap_days(cur, CRAWL_DAY) else []
        rows = [] if STALE else ev_rank(ev, cur, live_days)
        h1 = f'{name}{yr}　ポータブル電源 割引率ランキング（{end.month}月{end.day}日まで開催中）'
        title = f'{name}{yr} ポータブル電源 割引率ランキング【{_md(CRAWL_DAY)}更新・開催中】｜ポタ電カタログ'
        top = (f'いちばん値下がりしているのは<b>{_e(rows[0][0]["_fn"])}</b>（いつもの売値より<b>−{_pct(rows[0][1]["disc"])}</b>）です。' if rows else '')
        desc = (f'{name}{yr}（{_short_span(cur)}）で本当に安くなったポータブル電源を、いつもの実売価格からの値下がり率で毎朝ランキング。'
                f'{_src_word(ev)}の価格で比べ、過去最安・円/Wh・総合評価つき。')
        intro = (f'<div class="evh"><b class="big">開催中：{_span(cur)}</b> {_status_badge(cur)}'
                 + (f'<br>本セールは{_when(_dt(cur["main_start"]))}から（それまでは先行セール）' if cur.get('main_start') and _dt(cur['main_start']) > EV_NOW else '')
                 + f'<br><span class="m" style="font-size:12px;color:var(--muted)">{_e(ev["about"])}</span></div>')
        if STALE:
            rank_html = f'<p class="warn">価格データの更新が止まっているため（最後に取れたのは{_md(CRAWL_DAY)}）、いまはランキングを出していません。</p>'
        elif not live_days:
            rank_html = '<p>セールが始まってから、まだ朝の価格を取れていません。翌朝6時ごろの価格からランキングが出ます。</p>'
        elif rows:
            rank_html = (f'<h2>今朝の割引率ランキング（{len(rows)}機種）</h2>'
                         f'<p>{_md(CRAWL_DAY)}朝6時ごろの価格で、セールが始まる前のいつもの売値より{int(MIN_DISC * 100)}%以上安く、総合評価{MIN_SCORE}点以上の機種です。{top}</p>'
                         + _ev_table(rows[:30], ev, True))
        else:
            rank_html = f'<h2>今朝の割引率ランキング</h2><p>{_md(CRAWL_DAY)}朝の価格では、いつもの売値より{int(MIN_DISC * 100)}%以上安くなっている機種は見つかりませんでした。</p>'
        body = intro + (_EV_AMZ_NOTE if ev['shop'] == 'amazon' else '') + rank_html + _ev_js('live', cur)
        if rows:
            ld.append({"@context": "https://schema.org", "@type": "ItemList", "name": h1, "numberOfItems": len(rows),
                       "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": p['_fn'], "url": f"{SITE}/p/{p['_slug']}/"}
                                           for i, (p, s) in enumerate(rows[:30])]})
    else:
        pdays, prows = _prev_result(ev, prev)
        if phase == 'preview':
            yr = _dt(nxt['start']).year
            left = (_dt(nxt['start']).date() - EV_NOW.date()).days
            h1 = f'{name}{yr}はいつから？ ポータブル電源はいくら下がるか（前回の値下がりと予定）'
            title = f'{name}{yr}はいつから？ポータブル電源の予定と前回の値下がり｜ポタ電カタログ'
            desc = (f'{name}{yr}は{_short_span(nxt)}' + ('（見込み）' if nxt.get('status') == '見込み' else '') +
                    f'。ポータブル電源が前回どこまで下がったかを、毎朝記録している{_src_word(ev)}の価格から振り返り。開催中は割引率ランキングに自動で切り替わります。')
            intro = (f'<div class="evh"><b class="big">次回：{_span(nxt)}</b> {_status_badge(nxt)}'
                     f'<br>あと{left}日。始まったら、このページが今朝の価格での割引率ランキングに自動で切り替わります。'
                     f'<br><span style="font-size:12px;color:var(--muted)">{_e(ev["about"])}</span></div>')
            js = _ev_js('preview', nxt)
        else:
            ref = prev or nxt
            yr = _dt(ref['start']).year
            h1 = f'{name}{yr} ポータブル電源の値下がり結果と次回の予定' if prev else f'{name}{yr} ポータブル電源のセール予定'
            title = f'{h1}｜ポタ電カタログ'
            desc = ((f'{name}{yr}（{_short_span(prev)}）でポータブル電源がどこまで下がったかを、毎朝記録した{_src_word(ev)}の価格でまとめました。' if prev else
                     f'{name}でポータブル電源はいくら下がる？') +
                    (f'次回は{_dt(nxt["start"]).year}年{_dt(nxt["start"]).month}月ごろ' + ('の見込み' if nxt.get('status') == '見込み' else '') + '。' if nxt else ''))
            intro = (f'<div class="evh"><b class="big">' + (f'{_e(_run_name(ev, prev))}は終了しました（{_span(prev)}' + ('・日程は見込み' if prev.get('status') == '見込み' else '') + '）' if prev else 'まだ開催前です') + '</b>'
                     + (f'<br>次回：{_span(nxt)} {_status_badge(nxt)}　開始の{EV_PREVIEW_DAYS}日前から、このページが予告に切り替わります。' if nxt else '<br>次回の日程はまだ分かっていません。')
                     + f'<br><span style="font-size:12px;color:var(--muted)">{_e(ev["about"])}</span></div>')
            js = ''
        if prev and prows:
            mx = prows[0]
            res = (f'<h2>前回（{_e(_run_name(ev, prev))}）の結果：{len(prows)}機種が{int(MIN_DISC * 100)}%以上値下がり</h2>'
                   f'<p>{_span(prev)}の期間中、毎朝6時ごろに取った価格のうち一番安かった値段を、セール前のいつもの売値（下の「このページの見かた」）と比べました。'
                   f'いちばん下がったのは<b>{_e(mx[0]["_fn"])}</b>で<b>−{_pct(mx[1]["disc"])}</b>（{_yen(mx[1]["now"])}）でした。'
                   'セール中の時間限定の値下げは朝の記録に入らないことがあるので、実際にはもう少し安い時間があった可能性があります。</p>'
                   + _ev_table(prows[:20], ev, False))
            rows = prows
        elif prev:
            res = (f'<h2>前回（{_e(_run_name(ev, prev))}）の結果</h2><p>' +
                   ('毎朝の価格の記録（2026年9月から）が始まる前、または記録が足りない回のため、値下がり率は計算できていません。下の「編集部が記録した過去のセール価格」を目安にしてください。'
                    if not pdays else
                    f'期間中の朝の価格で、いつもの売値より{int(MIN_DISC * 100)}%以上下がった機種はありませんでした。') + '</p>')
        else:
            res = ''
        body = intro + (_EV_AMZ_NOTE if ev['shop'] == 'amazon' else '') + res + js
    scope = (f'<h2>このページの見かた</h2><ul><li><b>使っている価格</b>：{_ev_scope(ev)}。</li>'
             f'<li><b>割引率</b>は、定価ではなく<b>セールが始まる前のいつもの売値</b>からの値下がり率です。いつもの売値は、その回の開始の{EV_BASE_FROM}〜{EV_BASE_TO}日前の中央値と、開始直前7日間の中央値のうち低いほう（セールの前からすでに下がっていた分は、このセールの値下げに数えません）。「〇%OFF」表示の多くは定価が基準なので、それより小さく出ます。</li>'
             f'<li>検索結果が別の商品とまぎれている疑いがある価格（他の機種と同じ商品に当たっている・日によって大きく揺れる・安すぎる）は使っていません。総合評価{MIN_SCORE}点未満の機種も外しています。</li>'
             '<li>セール価格は時間や在庫で変わります。買う前に必ず販売ページで今の価格を確かめてください。</li></ul>')
    others = [e for e in _EV['events'] if e['slug'] != ev['slug']]
    other_html = ('<div class="rel"><h2>ほかのセール</h2><ul class="lnk">' +
                  ''.join(f'<li><a href="{SITE}/{SALE_PATH}/{e["slug"]}/">{_e(e["name"])}</a></li>' for e in others) + '</ul></div>')
    full = (crumbs_html(crumbs) + '<article class="art">' + f'<h1>{_e(h1)}</h1><div class="upd">最終更新：{EV_TODAY}・ポタ電カタログ編集部（日程は公式発表と報道から。毎朝自動で更新）</div>'
            + body + _notes_html(ev, notes) + sched_html + scope
            + f'<p><a class="btn" href="{SITE}/{SALE_PATH}/">いま全機種で本当に安いのは？割引率ランキングを見る →</a></p>'
            + other_html + f'<div class="rel"><h2>用途別ランキング</h2>{guide_nav()}</div>'
            + f'<p><a href="{SITE}/">全{N}機種を条件で絞り込んで比較する →</a>　<a href="{SITE}/policy/">採点と掲載の方針</a></p></article>')
    ld.append({"@context": "https://schema.org", "@type": "Article", "headline": h1, "dateModified": EV_TODAY, "inLanguage": "ja",
               "author": {"@type": "Organization", "name": "ポタ電カタログ編集部"}, "publisher": {"@type": "Organization", "name": "ポタ電カタログ", "url": SITE + '/'}})
    os.makedirs(os.path.join(ROOT, 'docs', SALE_PATH, ev['slug']), exist_ok=True)
    open(os.path.join(ROOT, 'docs', SALE_PATH, ev['slug'], 'index.html'), 'w', encoding='utf-8').write(
        page(title, desc[:158], url, f'<style>{SALE_CSS}{EV_CSS}</style>' + full, ld))
    new_urls.append((url, EV_TODAY if phase == 'live' else max(since, '2026-12-05')))
    EV_PAGES.append(dict(ev=ev, phase=phase, cur=cur, nxt=nxt, prev=prev, url=url, n=len(rows), top=rows[0] if rows else None))

for _ev in _EV['events']:
    _project_runs(_ev)
    build_event(_ev)

# ---------- /sale/（ハブ）とトップに出す入口 ----------
_order = {'amazon': 0, 'rakuten': 1, 'maker': 2}
EV_LIVE = sorted([x for x in EV_PAGES if x['phase'] == 'live'], key=lambda x: (_order[x['ev']['shop']], x['cur']['end']))
EV_NEXT = sorted([x for x in EV_PAGES if x['phase'] != 'live' and x['nxt']], key=lambda x: x['nxt']['start'])
EV_DONE = sorted([x for x in EV_PAGES if x['prev'] and x['phase'] != 'live' and _dt(x['prev']['end']) >= EV_NOW - datetime.timedelta(days=120)],
                 key=lambda x: x['prev']['end'], reverse=True)

def _ev_li_live(x):
    e, r = _dt(x['cur']['end']), x['cur']
    t = x['top']
    return (f'<li><a href="{x["url"]}"><b>{_e(x["ev"]["name"])}</b></a>（{_SHOP_LABEL[x["ev"]["shop"]]}）　{_short_span(r)}・<b>{e.month}/{e.day} {e.hour}:{e.minute:02d}まで</b>'
            + (f'<div class="m">今朝{x["n"]}機種が値下がり。最大は{_e(t[0]["_fn"])} −{_pct(t[1]["disc"])}</div>' if t else '') + '</li>')

EV_HUB_HTML = ''
if EV_PAGES:
    EV_HUB_HTML = (f'<style>{EV_CSS}</style><h2 id="sale-events">セールごとの特設ページ</h2>'
                   + (f'<p><b>開催中のセール（{len(EV_LIVE)}）</b></p><ul class="evl">' + ''.join(_ev_li_live(x) for x in EV_LIVE) + '</ul>' if EV_LIVE else '<p>いま開催中の大型セールはありません。</p>')
                   + ('<p><b>次の予定</b></p><ul class="evl">' + ''.join(
                       f'<li><a href="{x["url"]}">{_e(x["ev"]["name"])}</a>　{_span(x["nxt"])} {_status_badge(x["nxt"])}</li>' for x in EV_NEXT[:8]) + '</ul>' if EV_NEXT else '')
                   + ('<p><b>終わったセール（前回の結果）</b></p><ul class="evl">' + ''.join(
                       f'<li><a href="{x["url"]}">{_e(_run_name(x["ev"], x["prev"]))}の結果</a>　<span class="m">{_short_span(x["prev"])}' +
                       (f'・{x["n"]}機種が値下がり' if x['n'] else '') + '</span></li>' for x in EV_DONE[:8]) + '</ul>' if EV_DONE else ''))

EV_TOP_HTML = ''
if EV_LIVE:
    EV_TOP_HTML = ('<div style="margin:0 0 6px"><b>開催中のセール：</b>' + '・'.join(
        f'<a href="{x["url"]}">{_e(x["ev"]["name"])}</a><span style="font-size:12px;color:var(--ink2)">（{_dt(x["cur"]["end"]).month}/{_dt(x["cur"]["end"]).day}まで）</span>'
        for x in EV_LIVE) + '</div>')
else:
    _soon = [x for x in EV_NEXT if x['phase'] == 'preview'][:2]
    if _soon:
        EV_TOP_HTML = ('<div style="margin:0 0 6px"><b>もうすぐ：</b>' + '・'.join(
            f'<a href="{x["url"]}">{_e(x["ev"]["name"])}</a><span style="font-size:12px;color:var(--ink2)">（{_dt(x["nxt"]["start"]).month}/{_dt(x["nxt"]["start"]).day}から' +
            ('・見込み' if x['nxt'].get('status') == '見込み' else '') + '）</span>' for x in _soon) + '</div>')
print('SALE EVENTS: ' + ' / '.join(f'{x["ev"]["slug"]}={x["phase"]}' + (f'({x["n"]})' if x['n'] else '') for x in EV_PAGES))
