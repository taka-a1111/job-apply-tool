#!/usr/bin/env python3
"""SOKUDAN の通知メールに載った案件を Cast に platform「SOKUDAN」で登録する（2026-11-18〜）。

使い方:
  CAST_TOKEN=... python3 -I sokudan_mail_import.py [--dry-run] [--text メール本文.txt] [案件番号 ...]
  --text には Gmail から集めた件名・本文をそのまま書いたファイルを渡す。
  sokudan.work/top/projects/<番号> と「案件No.<番号>」を拾う（番号は数字・英数字の両方）。番号を直接並べてもよい。

募集中（state=opened）のものだけを登録する。応募するかの判定はしない（Claude が全文を読んで決める）。
Cast に登録済みの URL は読まない。ページの取得は sokudan_import.py と同じく 1.5 秒間隔・ログインなし。
最後の行に {"new":件数,"rows":[{"row","id","title"}],"skipped":{...}} を出す。
"""
import json
import os
import re
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sokudan_import as S  # noqa: E402


def ids_from_text(text):
    # 案件の番号は数字（22624）と英数字（PYAneXvj7M7U、2026-12〜）の両方がある
    found = re.findall(r"sokudan\.work/top/projects/([A-Za-z0-9]+)", text)
    found += re.findall(r"案件No\.?\s*([A-Za-z0-9]+)", text)
    skip = {"professions", "remote_types", "skills", "categories"}
    return [f for f in found if f not in skip]


def known_urls_all():
    """jobs（一覧に出る行）に加えて、記録済みで一覧から消えた行も含めた直近の URL を集める。"""
    known = S.cast_known_urls()
    try:
        base = f"{S.CAST_URL}?api=1&token={S.CAST_TOKEN}"
        req = urllib.request.Request(f"{base}&action=jobs", headers={"User-Agent": S.UA})
        rows = json.loads(urllib.request.urlopen(req, timeout=120).read().decode("utf-8")).get("jobs", [])
        top = max([int(j.get("row") or 0) for j in rows] + [0]) + 300
        for start in range(max(2, top - 2400), top, 300):
            req = urllib.request.Request(f"{base}&action=rowdump&from={start}&n=300", headers={"User-Agent": S.UA})
            d = json.loads(urllib.request.urlopen(req, timeout=120).read().decode("utf-8"))
            known |= {r.get("url", "") for r in d.get("rows", []) if r.get("platform") == "SOKUDAN"}
    except Exception as e:  # 取れなくても jobs の分で続ける（importjobs も同じ URL を弾く）
        print("rowdump error", e, file=sys.stderr)
    return known


def main():
    dry = "--dry-run" in sys.argv
    args = sys.argv[1:]
    if "--text" in args:
        k = args.index("--text")
        args = args[:k] + args[k + 2:]
    ids = [a for a in args if re.fullmatch(r"[A-Za-z0-9]+", a)]
    if "--text" in sys.argv:
        path = sys.argv[sys.argv.index("--text") + 1]
        ids += ids_from_text(open(path, encoding="utf-8").read())
    ids = list(dict.fromkeys(ids))
    if not S.CAST_TOKEN and not dry:
        print("CAST_TOKEN がありません", file=sys.stderr)
        sys.exit(1)
    known = known_urls_all() if S.CAST_TOKEN else set()
    jobs, skipped, seen = [], {}, set()
    for i in ids:
        url = f"{S.BASE}/top/projects/{i}"
        if url in known:
            skipped["known"] = skipped.get("known", 0) + 1
            continue
        try:
            page = S.get(url)
            p = S.next_data(page)["props"]["pageProps"]["staticProject"]
        except Exception as e:  # 1件の失敗で全体を止めない
            print("detail error", i, e, file=sys.stderr)
            skipped["error"] = skipped.get("error", 0) + 1
            continue
        # 同じ案件に数字の番号（id）と英数字の番号（publicId）があるので、両方で重複を見る
        num_url = f"{S.BASE}/top/projects/{p.get('id')}"
        pub_url = f"{S.BASE}/top/projects/{p['publicId']}" if p.get("publicId") else url
        if num_url in known or pub_url in known or str(p.get("id")) in seen:
            skipped["known"] = skipped.get("known", 0) + 1
            continue
        seen.add(str(p.get("id")))
        url = pub_url
        if p.get("state") != "opened":
            skipped["closed"] = skipped.get("closed", 0) + 1
            continue
        reward, corp, full = S.parse_detail(page, p)
        at = (p.get("projectAvailableTime") or {}).get("label", "")
        rt = (p.get("remoteType") or {}).get("label", "")
        jobs.append({"platform": "SOKUDAN", "title": p.get("title", ""), "url": url, "reward": reward,
                     "summary": full.split("案件概要", 1)[-1][:120].replace("\n", " "),
                     "genre": (p.get("primaryProfession") or {}).get("label", ""), "deadline": "",
                     "entry": f"{at}／{rt}", "clientName": corp, "fullText": full})
    rows = []
    if dry:
        json.dump(jobs, open("sokudan_mail_jobs.json", "w"), ensure_ascii=False, indent=1)
    else:
        for k in range(0, len(jobs), 10):
            res = S.cast_import(jobs[k:k + 10])
            try:
                for r in json.loads(res).get("rows", []):
                    if r.get("status") != "added":  # 登録済み（一覧に出ない記録済みの行を含む）
                        skipped["exists"] = skipped.get("exists", 0) + 1
                        continue
                    rows.append({"row": r.get("row"), "id": r.get("url", "").rsplit("/", 1)[-1]})
            except Exception:
                print(res, file=sys.stderr)
    titles = {j["url"].rsplit("/", 1)[-1]: j["title"] for j in jobs}
    for r in rows:
        r["title"] = titles.get(r["id"], "")[:60]
    print(json.dumps({"new": len(rows) if not dry else len(jobs), "rows": rows, "skipped": skipped}, ensure_ascii=False))


if __name__ == "__main__":
    main()
