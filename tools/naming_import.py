#!/usr/bin/env python3
"""クラウドワークスのネーミング・キャッチコピーのコンペを Cast に取り込む（2026-12-01）。

使い方：CAST_TOKEN=… python3 -I naming_import.py [--dry-run]
- 一覧：カテゴリー34（ネーミング募集）・35（キャッチフレーズ・コピーライティング）×コンペ（ログインなしで読める）
- 外すもの：募集終了、締切まで1日未満、ログインが必要な募集、生成AIの使用可否が NG、本文で生成AIを制限、報酬が下限未満（Cast の設定「最低報酬額」）
- 取り込み：importjobs（platform クラウドワークス、genre「ネーミング」、本文の先頭は【クラウドワークス ネーミングコンペ #番号】）
- 固定報酬のネーミング募集は GAS の検索設定（カテゴリー34・35）で取るので、ここでは扱わない
最後の行に {"found":…, "new":…, "rows":[…], "rejected":[…]} を出す。
"""
import html, json, os, re, sys, time, urllib.request, datetime

EXEC = "https://script.google.com/macros/s/AKfycbyKXod-eJoMSsFRLud1QC-OvqmrL4KTxhC9Tvqjp0EeAMwhp1D44hi-yZy6tw-bnsXmJg/exec"
TOKEN = os.environ.get("CAST_TOKEN", "")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0"}
CATS = {34: "ネーミング", 35: "キャッチコピー"}
MIN_PRICE = 5000  # 1件の合計報酬の下限。Cast の設定「最低報酬額」があればそちらを使う
MIN_HOURS = 24    # 締切までの時間。Cast の設定「コンペの締切までの時間」があればそちらを使う
AI_LIMIT = re.compile(r"(生成\s*AI|ＡＩ|AI\s*(?:で|に|を|の|による|生成|ツール|出力|作成|使用|利用))[^。\n]{0,40}(そのまま[^。\n]{0,10}(不可|禁止|ご遠慮|NG|お断り|対象外)|補助(のみ|的な?利用に?限|程度)|参考程度|使用(不可|禁止|NG)|利用(不可|禁止|NG)|禁止|ご遠慮|お断り|不可|(?<![A-Za-z])NG)")
AI_OK = re.compile(r"(使用可|使用OK|利用可|利用OK|使用して(も)?(いい|良い|大丈夫|構いません)|問題ありません)")


def get(url, retry=3):
    for i in range(retry):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            if i == retry - 1:
                raise
            time.sleep(3)


def strip(s):
    s = re.sub(r"<br\s*/?>", "\n", s or "", flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    s = re.sub(r"[ \t　]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def offers(page):
    t = html.unescape(page)
    i = t.find('"job_offers":[')
    if i < 0:
        return []
    j = t.index("[", i)
    depth, ins, esc = 0, False, False
    for k in range(j, len(t)):
        c = t[k]
        if esc:
            esc = False; continue
        if c == "\\":
            esc = True; continue
        if c == '"':
            ins = not ins; continue
        if ins:
            continue
        if c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return json.loads(t[j:k + 1])
    return []


def detail(url):
    raw = get(url)
    fields, ai = [], ""
    p = raw.find("生成AIの使用可否")
    if p >= 0:
        seg = raw[raw.rfind("<table", 0, p):raw.find("</table>", p)]
        for m in re.finditer(r"<tr[^>]*>([\s\S]*?)</tr>", seg):
            th = re.search(r"<th[^>]*>([\s\S]*?)</th>", m.group(1))
            td = re.search(r"<td[^>]*>([\s\S]*?)</td>", m.group(1))
            if not th or not td:
                continue
            k = re.sub(r"\s+", "", strip(th.group(1)))
            v = re.sub(r"\s+", " ", strip(td.group(1)))
            if k == "生成AIの使用可否":
                ai = v.strip()
            if k and v and k != "応募期限まで":
                fields.append((k, v))
    body = ""
    d = re.search(r'<table[^>]*class="[^"]*job_offer_detail_table[^"]*"[^>]*>([\s\S]*?)</table>', raw, re.I)
    if d:
        body = strip(d.group(1))
    att = [(strip(n), "https://crowdworks.jp" + h) for h, n in re.findall(r'<a class="attached_item"[^>]*href="(/attachments/[^"?]+)"[\s\S]*?class="file_name">([^<]*)<', raw)]
    return ai, fields, body, att


def hours_left(day):
    try:
        end = datetime.datetime.strptime(day, "%Y-%m-%d") + datetime.timedelta(days=1)
        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(hours=9)
        return (end - now).total_seconds() / 3600
    except Exception:
        return 999


def cast_settings():
    """Cast の設定（右上の検索設定）を {項目名: 値} で返す。読めなければ空。"""
    try:
        req = urllib.request.Request(f"{EXEC}?api=1&action=searchSettings&token={TOKEN}")
        with urllib.request.urlopen(req, timeout=120) as r:
            return {x["k"]: x["v"] for x in json.loads(r.read()).get("settings", [])}
    except Exception:
        return {}


def existing_urls():
    req = urllib.request.Request(f"{EXEC}?api=1&action=jobs&token={TOKEN}")
    with urllib.request.urlopen(req, timeout=120) as r:
        return {j["url"] for j in json.loads(r.read())["jobs"]}


def main():
    global MIN_PRICE, MIN_HOURS
    dry = "--dry-run" in sys.argv
    conf = cast_settings() if TOKEN else {}
    if conf.get("ネーミングのコンペを取得") is False:
        print(json.dumps({"found": 0, "new": 0, "titles": [], "rows": [], "rejected": [], "off": "設定で止めています"}, ensure_ascii=False))
        return
    MIN_PRICE = conf.get("最低報酬額", MIN_PRICE)
    MIN_HOURS = conf.get("コンペの締切までの時間", MIN_HOURS)
    have = existing_urls() if TOKEN else set()
    found, add, rej, seen = 0, [], [], set()
    for cat, label in CATS.items():
        page = get(f"https://crowdworks.jp/public/jobs/search?category_id={cat}&payment_type=competition&order=new&hide_expired=true")
        for it in offers(page):
            jo = it.get("job_offer", {})
            jid = str(jo.get("id") or "")
            if not jid or int(jo.get("category_id") or cat) not in CATS:
                continue
            found += 1
            url = "https://crowdworks.jp/public/jobs/" + jid
            title = (jo.get("title") or "")[:150]
            price = ((it.get("payment") or {}).get("competition_payment") or {}).get("competition_price") or 0
            if url in have or url in seen:
                continue
            seen.add(url)
            if jo.get("status") and jo["status"] != "released":
                continue
            if jo.get("expired_on") and hours_left(jo["expired_on"]) < MIN_HOURS:
                rej.append([jid, f"締切まで{MIN_HOURS}時間未満"]); continue
            if jo.get("is_login_required"):
                rej.append([jid, "ログインが必要な募集"]); continue
            if price and price < MIN_PRICE:
                rej.append([jid, f"報酬{price}円"]); continue
            time.sleep(1.5)
            try:
                ai, fields, body, att = detail(url)
            except Exception as e:
                rej.append([jid, "詳細が読めない"]); continue
            text = (jo.get("description_digest") or "") + "\n" + body
            if ai == "NG":
                rej.append([jid, "生成AIの使用可否：NG"]); continue
            m = AI_LIMIT.search(text)
            if m and not AI_OK.search(m.group(0)):
                rej.append([jid, "本文で生成AIを制限：" + m.group(0)[:30]]); continue
            n = ((it.get("entry") or {}).get("competition_entry") or {}).get("num_proposal_products")
            reward = f"{price:,}円（税込）" if price else ""
            client = (it.get("client") or {}).get("username") or ""
            lines = [f"【クラウドワークス {label}コンペ #{jid}】",
                     f"報酬：{reward or '記載なし'}／提案数：{n if n is not None else '不明'}件／応募期限：{jo.get('expired_on') or '不明'}",
                     f"クライアント：{client}"]
            lines += [f"{k}：{v}" for k, v in fields]
            if att:
                lines += ["", "【添付ファイル】"] + [x for a in att for x in ("・" + a[0], a[1])]
            lines += ["", "【依頼内容】", body or "（本文なし）"]
            add.append({"platform": "クラウドワークス", "title": title, "url": url, "reward": reward,
                        "summary": re.sub(r"\s+", " ", jo.get("description_digest") or "")[:150],
                        "genre": "ネーミング", "deadline": jo.get("expired_on") or "",
                        "entry": f"提案 {n}件" if n is not None else "", "clientName": client,
                        "fullText": "\n".join(lines)[:45000]})
    rows = []
    if add and not dry:
        for i in range(0, len(add), 10):
            payload = json.dumps({"token": TOKEN, "action": "importjobs", "jobs": add[i:i + 10]}).encode()
            req = urllib.request.Request(f"{EXEC}?api=1&token={TOKEN}", data=payload, headers={"Content-Type": "text/plain"})
            with urllib.request.urlopen(req, timeout=180) as r:
                res = json.loads(r.read())
            rows += res.get("rows", [])
    print(json.dumps({"found": found, "new": len(add), "titles": [a["title"][:40] for a in add],
                      "rows": rows, "rejected": rej}, ensure_ascii=False))


if __name__ == "__main__":
    main()
