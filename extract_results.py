from __future__ import annotations

import argparse
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from bs4 import BeautifulSoup

DEFAULT_BASE = "http://103.183.38.66:81"
ELECTION_TYPE_NATIONAL = "1"
CANDIDATE_TYPE_MP = "1"

BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

SESSION = requests.Session()
SESSION.headers.update(
    {
        "User-Agent": "Mozilla/5.0 (compatible; ElectionExtract/1.0)",
        "Accept-Language": "bn,en;q=0.9",
    }
)


def bn_to_int(text: str | None) -> int:
    if not text:
        return 0
    s = str(text).strip().translate(BN_DIGITS).replace(",", "")
    if not s:
        return 0
    return int(s)


def get_json(base: str, path: str, params: dict[str, Any], timeout: int = 120) -> dict:
    url = f"{base.rstrip('/')}{path}"
    for attempt in range(3):
        try:
            r = SESSION.get(url, params=params, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError):
            if attempt == 2:
                raise
            time.sleep(1.5 * (attempt + 1))
    return {}


def get_text(base: str, path: str, params: dict[str, Any], timeout: int = 120) -> str:
    url = f"{base.rstrip('/')}{path}"
    for attempt in range(3):
        try:
            r = SESSION.get(url, params=params, timeout=timeout)
            r.raise_for_status()
            return r.text
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(1.5 * (attempt + 1))
    return ""


def resolve_election_id(schedules: list[dict], prefer_substring: str | None) -> int:
    if prefer_substring:
        for e in schedules:
            if prefer_substring in (e.get("election_name") or ""):
                return int(e["electionID"])
    for e in schedules:
        name = e.get("election_name") or ""
        if "গণভোট ২০২৬" in name or "নির্বাচন ও গণভোট ২০২৬" in name:
            return int(e["electionID"])
    for e in schedules:
        name = e.get("election_name") or ""
        if "ত্রয়োদশ জাতীয় সংসদ নির্বাচন" in name and "আসনের" not in name and "শূন্য" not in name:
            return int(e["electionID"])
    return int(schedules[0]["electionID"])


def find_zilla_id(zillas: list[dict], name_substring: str) -> str | None:
    for z in zillas:
        if name_substring in (z.get("zilla_name") or ""):
            return str(z["zillaID"])
    return None


_CENTER_ID_RE = re.compile(r"getCenterResults\((\d+)\)")


def parse_center_rows(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", id="data-table")
    if not table:
        return []
    tbody = table.find("tbody")
    if not tbody:
        return []
    out: list[dict[str, Any]] = []
    for tr in tbody.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 8:
            continue
        m = _CENTER_ID_RE.search(str(tr))
        if not m:
            continue
        center_id = m.group(1)
        zilla = tds[0].get_text(strip=True)
        seat = tds[1].get_text(strip=True)
        center_no = tds[2].get_text(strip=True)
        center_name = tds[3].get_text(strip=True)
        valid_votes = bn_to_int(tds[4].get_text(strip=True))
        invalid_votes = bn_to_int(tds[5].get_text(strip=True))
        absent = bn_to_int(tds[6].get_text(strip=True))
        total_voters = bn_to_int(tds[7].get_text(strip=True))
        out.append(
            {
                "center_result_id": center_id,
                "জেলা": zilla,
                "নির্বাচনী আসন": seat,
                "কেন্দ্র নং": center_no,
                "ভোটকেন্দ্রের নাম": center_name,
                "বৈধ ভোট": valid_votes,
                "বাতিল ভোট": invalid_votes,
                "অনুপস্থিত ভোটার": absent,
                "মোট ভোটার": total_voters,
            }
        )
    return out


def parse_center_details(html: str) -> list[tuple[str, str, int]]:
    """Return list of (name, symbol, votes)."""
    soup = BeautifulSoup(html, "html.parser")
    body = soup.find("div", class_="modal-body")
    if not body:
        return []
    table = body.find("table")
    if not table:
        return []
    tb = table.find("tbody")
    if not tb:
        return []
    rows: list[tuple[str, str, int]] = []
    for tr in tb.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 3:
            continue
        name = " ".join(tds[0].get_text().split())
        symbol = " ".join(tds[1].get_text().split())
        votes = bn_to_int(tds[2].get_text(strip=True))
        rows.append((name, symbol, votes))
    return rows


def candidate_header(name: str, symbol: str) -> str:
    n = " ".join((name or "").split())
    sym = " ".join((symbol or "").split())
    if sym:
        return f"{n} ({sym})"
    return n


def fetch_details(
    base: str, election_id: int, center_result_id: str, timeout: int
) -> list[tuple[str, str, int]]:
    html = get_text(
        base,
        "/get/center-result/details",
        {"election_id": str(election_id), "id": center_result_id},
        timeout=timeout,
    )
    return parse_center_details(html)


def build_constituency_dataframe(
    base: str,
    election_id: int,
    center_html: str,
    max_workers: int,
    timeout: int,
) -> tuple[pd.DataFrame, list[str]]:
    rows = parse_center_rows(center_html)
    if not rows:
        cols = [
            "জেলা",
            "নির্বাচনী আসন",
            "কেন্দ্র নং",
            "ভোটকেন্দ্রের নাম",
            "বৈধ ভোট",
            "বাতিল ভোট",
            "অনুপস্থিত ভোটার",
            "মোট ভোটার",
            "মোট",
        ]
        return pd.DataFrame(columns=cols), []

    ids = [r["center_result_id"] for r in rows]
    details_map: dict[str, list[tuple[str, str, int]]] = {}

    def job(cid: str) -> tuple[str, list[tuple[str, str, int]]]:
        return cid, fetch_details(base, election_id, cid, timeout)

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {ex.submit(job, cid): cid for cid in ids}
        for fut in as_completed(futs):
            cid, det = fut.result()
            details_map[cid] = det

    key_order: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for r in rows:
        det = details_map.get(r["center_result_id"]) or []
        for name, sym, _ in det:
            k = (name, sym)
            if k not in seen:
                seen.add(k)
                key_order.append(k)

    headers = [candidate_header(n, s) for n, s in key_order]

    fixed = [
        "জেলা",
        "নির্বাচনী আসন",
        "কেন্দ্র নং",
        "ভোটকেন্দ্রের নাম",
        "বৈধ ভোট",
        "বাতিল ভোট",
        "অনুপস্থিত ভোটার",
        "মোট ভোটার",
    ]

    records: list[dict[str, Any]] = []
    for r in rows:
        det = details_map.get(r["center_result_id"]) or []
        vote_by_key = {(n, s): v for n, s, v in det}
        rec = {k: r[k] for k in fixed}
        for (n, s), h in zip(key_order, headers):
            v = vote_by_key.get((n, s), 0)
            rec[h] = v
        
        rec["মোট"] = (
            int(rec["বৈধ ভোট"])
            + int(rec["বাতিল ভোট"])
            + int(rec["অনুপস্থিত ভোটার"])
            + int(rec["মোট ভোটার"])
        )
        records.append(rec)

    df = pd.DataFrame.from_records(records)
    col_list = fixed + headers + ["মোট"]
    for c in col_list:
        if c not in df.columns:
            df[c] = 0 if c not in fixed else None
    df = df[col_list]

  
    v_sum = int(df["বৈধ ভোট"].sum())
    i_sum = int(df["বাতিল ভোট"].sum())
    a_sum = int(df["অনুপস্থিত ভোটার"].sum())
    t_sum = int(df["মোট ভোটার"].sum())
    summary = {
        "জেলা": "",
        "নির্বাচনী আসন": "",
        "কেন্দ্র নং": len(rows),
        "ভোটকেন্দ্রের নাম": "সর্বমোট",
        "বৈধ ভোট": v_sum,
        "বাতিল ভোট": i_sum,
        "অনুপস্থিত ভোটার": a_sum,
        "মোট ভোটার": t_sum,
        "মোট": v_sum + i_sum + a_sum + t_sum,
    }
    for h in headers:
        summary[h] = int(df[h].sum())

    df2 = pd.concat([df, pd.DataFrame([summary])], ignore_index=True)
    return df2, headers


def safe_filename(name: str) -> str:
    bad = '<>:"/\\|?*'
    out = "".join("_" if ch in bad else ch for ch in name.strip())
    return out or "constituency"


def run(
    base: str,
    output_dir: Path,
    zilla_filter: str | None,
    all_seats: bool,
    election_hint: str | None,
    max_workers: int,
    timeout: int,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    el = get_json(base, "/election-settings/get-election-bytype", {"election_typeID": ELECTION_TYPE_NATIONAL})
    schedules = el.get("election_schedules") or []
    if not schedules:
        raise SystemExit("No elections returned from API.")

    election_id = resolve_election_id(schedules, election_hint)
    election_name = next(
        (e.get("election_name") for e in schedules if int(e["electionID"]) == election_id),
        str(election_id),
    )
    print(f"Election ID {election_id}: {election_name}", flush=True)

    zj = get_json(base, "/election-settings/get-election-zilla", {"electionID": str(election_id)})
    zillas = zj.get("zillas") or []
    if not zillas:
        raise SystemExit("No zillas for this election.")

    if all_seats:
        zilla_jobs = [(str(z["zillaID"]), z.get("zilla_name") or z["zillaID"]) for z in zillas]
    else:
        if not zilla_filter:
            raise SystemExit("Provide --zilla or use --all-seats.")
        zid = find_zilla_id(zillas, zilla_filter)
        if not zid:
            raise SystemExit(f"Zilla not found containing: {zilla_filter!r}")
        name = next((z.get("zilla_name") for z in zillas if str(z["zillaID"]) == zid), zid)
        zilla_jobs = [(zid, name)]

    total_files = 0
    for zilla_id, zilla_name in zilla_jobs:
        cj = get_json(
            base,
            "/election/get-setting-constituency",
            {"zillaID": zilla_id, "electionID": str(election_id)},
        )
        constituencies = cj.get("constituencies") or []
        if not constituencies:
            print(f"  (skip) No seats for zilla {zilla_name}", flush=True)
            continue

        for cons in constituencies:
            cid = str(cons["constituencyID"])
            cname = cons.get("constituency_name") or cid
            params = {
                "election_type_id": ELECTION_TYPE_NATIONAL,
                "election_id": str(election_id),
                "candidate_type": CANDIDATE_TYPE_MP,
                "zilla_id": zilla_id,
                "constituency_id": cid,
                "upazilla_id": "",
                "municipality_id": "",
                "ward_id": "",
                "union_ward_id": "",
            }
            html = get_text(base, "/get/center-wise-result", params, timeout=timeout)
            df, _headers = build_constituency_dataframe(
                base, election_id, html, max_workers=max_workers, timeout=timeout
            )
            fn = safe_filename(cname) + ".xlsx"
            path = output_dir / fn
            if all_seats and path.exists():
                path = output_dir / f"{safe_filename(zilla_name)}_{safe_filename(cname)}.xlsx"
            with pd.ExcelWriter(path, engine="openpyxl") as writer:
                df.to_excel(writer, index=False, sheet_name="কেন্দ্র ভিত্তিক")
            total_files += 1
            print(f"  Wrote {path.name} ({len(df) - 1} centers + total row)", flush=True)

    print(f"Done. {total_files} Excel file(s) in {output_dir.resolve()}", flush=True)


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

    p = argparse.ArgumentParser(description="ECS center-wise results to Excel (per constituency).")
    p.add_argument("--base", default=DEFAULT_BASE, help="Portal base URL")
    p.add_argument(
        "--output-dir",
        type=Path,
        default=Path("output"),
        help="Directory for .xlsx files",
    )
    p.add_argument(
        "--zilla",
        default="কক্সবাজার",
        help="District name substring (Bengali). Ignored if --all-seats.",
    )
    p.add_argument(
        "--all-seats",
        action="store_true",
        help="Every constituency in every district for this election (~300 files).",
    )
    p.add_argument(
        "--election-name-contains",
        default=None,
        help="Override election pick: substring of নির্বাচনের নাম",
    )
    p.add_argument("--workers", type=int, default=12, help="Parallel detail requests per seat")
    p.add_argument("--timeout", type=int, default=120, help="HTTP timeout seconds")
    args = p.parse_args()

    try:
        run(
            base=args.base,
            output_dir=args.output_dir,
            zilla_filter=None if args.all_seats else args.zilla,
            all_seats=args.all_seats,
            election_hint=args.election_name_contains,
            max_workers=max(1, args.workers),
            timeout=args.timeout,
        )
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
