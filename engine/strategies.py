"""Strategy registry: every strategies/<name>/ the engine may run, and why the others are skipped. Stdlib only.

A strategy is a folder with RULES.md (frontmatter: name, status, optional share and
allowed_markets), params.json (factor parameters for the shared engine), and, before
it may trade, review.json written by scripts/strategy_review.py and signed with the
desk's gate key over the exact RULES.md and params.json bytes. Editing either file
voids the review; the engine then treats the strategy as draft.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import re

from engine.signals import DEFAULT_PARAMS

REVIEW_MAX_AGE_DAYS = 14
STATUSES = ("draft", "paper", "live")


def parse_frontmatter(text: str) -> dict:
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 4)
    if end < 0:
        return {}
    out: dict = {}
    for line in text[4:end].splitlines():
        m = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
        if not m:
            continue
        key, value = m.group(1), m.group(2).strip()
        if value.startswith("[") and value.endswith("]"):
            out[key] = [v.strip().strip("'\"") for v in value[1:-1].split(",") if v.strip()]
        else:
            out[key] = value.strip("'\"")
    return out


def files_digest(folder: str) -> str:
    digest = hashlib.sha256()
    for name in ("RULES.md", "params.json"):
        path = os.path.join(folder, name)
        try:
            with open(path, "rb") as handle:
                digest.update(name.encode())
                digest.update(handle.read())
        except OSError:
            digest.update(name.encode())
            digest.update(b"<missing>")
    return digest.hexdigest()


def review_token(key: bytes, files_sha: str, verdict: str, reviewed_at: str) -> str:
    return hmac.new(key, f"{files_sha}|{verdict}|{reviewed_at}".encode("ascii"), hashlib.sha256).hexdigest()


def load_review(folder: str, key: bytes | None, now: dt.datetime) -> tuple[dict | None, str]:
    """(review, reason). review is None when absent, unsigned, stale or for other bytes."""
    path = os.path.join(folder, "review.json")
    if not os.path.exists(path):
        return None, "no review.json; run scripts/strategy_review.py"
    try:
        with open(path, encoding="utf-8") as handle:
            review = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"review.json unreadable: {exc}"
    if review.get("files_sha256") != files_digest(folder):
        return None, "RULES.md or params.json changed since the review; rerun strategy_review.py"
    if key is None:
        return None, "no gate key to verify the review"
    expected = review_token(key, review.get("files_sha256", ""), review.get("verdict", ""), review.get("reviewed_at", ""))
    if not hmac.compare_digest(expected, str(review.get("token", ""))):
        return None, "review token does not verify against this desk's gate key"
    try:
        reviewed = dt.datetime.strptime(review["reviewed_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except (KeyError, ValueError):
        return None, "review has no usable reviewed_at"
    if now - reviewed > dt.timedelta(days=REVIEW_MAX_AGE_DAYS):
        return None, f"review older than {REVIEW_MAX_AGE_DAYS} days; rerun strategy_review.py"
    if review.get("verdict") != "eligible":
        return review, f"review verdict {review.get('verdict')}: {', '.join(review.get('failed', []))}"
    return review, "review eligible"


def load_paper_record(folder: str, key: bytes | None, review: dict) -> tuple[dict | None, str]:
    """(record, reason): the signed paper record for exactly this review with verdict ready, else None."""
    path = os.path.join(folder, "paper-record.json")
    if not os.path.exists(path):
        return None, "no paper-record.json; run scripts/paper_record.py after enough testnet trades"
    try:
        with open(path, encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"paper-record.json unreadable: {exc}"
    if record.get("review_files_sha256") != review.get("files_sha256"):
        return None, "paper record belongs to a different review; rerun paper_record.py"
    if key is None:
        return None, "no gate key to verify the paper record"
    expected = review_token(key, record.get("review_files_sha256", ""), f"paper:{record.get('verdict', '')}", record.get("recorded_at", ""))
    if not hmac.compare_digest(expected, str(record.get("token", ""))):
        return None, "paper record token does not verify against this desk's gate key"
    if record.get("verdict") != "ready":
        return record, f"paper record {record.get('verdict')}: {', '.join(record.get('failed', []))}"
    return record, "paper record ready"


def discover(desk_root: str, key: bytes | None, mode: str, now: dt.datetime) -> tuple[list[dict], list[dict]]:
    """Returns (runnable, skipped). Each runnable has name, folder, status, params, share, allowed_markets, review."""
    root = os.path.join(desk_root, "strategies")
    runnable, skipped = [], []
    if not os.path.isdir(root):
        return runnable, skipped
    for name in sorted(os.listdir(root)):
        folder = os.path.join(root, name)
        rules = os.path.join(folder, "RULES.md")
        if not os.path.isfile(rules):
            continue
        with open(rules, encoding="utf-8") as handle:
            fm = parse_frontmatter(handle.read(6000))
        status = fm.get("status", "draft")
        entry = {"name": name, "folder": folder, "status": status}
        if status not in STATUSES:
            skipped.append({**entry, "reason": f"unknown status {status!r}"})
            continue
        if status == "draft":
            skipped.append({**entry, "reason": "status draft"})
            continue
        if status == "paper" and mode == "mainnet":
            skipped.append({**entry, "reason": "status paper but policy mode is mainnet"})
            continue
        review, reason = load_review(folder, key, now)
        if review is None or review.get("verdict") != "eligible":
            skipped.append({**entry, "reason": reason})
            continue
        if status == "live":
            record, why = load_paper_record(folder, key, review)
            if record is None or record.get("verdict") != "ready":
                skipped.append({**entry, "reason": f"status live without a ready paper record: {why}"})
                continue
        params = dict(DEFAULT_PARAMS)
        params_path = os.path.join(folder, "params.json")
        if os.path.exists(params_path):
            try:
                with open(params_path, encoding="utf-8") as handle:
                    params.update(json.load(handle))
            except (OSError, json.JSONDecodeError) as exc:
                skipped.append({**entry, "reason": f"params.json unreadable: {exc}"})
                continue
        try:
            share = float(fm.get("share", 1.0))
        except ValueError:
            share = 1.0
        allowed = fm.get("allowed_markets")
        runnable.append({**entry, "params": params, "share": max(0.0, min(1.0, share)),
                         "allowed_markets": allowed if isinstance(allowed, list) else None, "review": review})
    return runnable, skipped


def allocate_slots(strategies: list[dict], max_positions: int) -> dict[str, int]:
    """Split the position budget by share; every runnable strategy gets at least one slot if any exist."""
    if not strategies:
        return {}
    total = sum(s["share"] for s in strategies) or 1.0
    slots = {s["name"]: int(max_positions * s["share"] / total) for s in strategies}
    leftover = max_positions - sum(slots.values())
    for s in sorted(strategies, key=lambda x: -x["share"]):
        if leftover <= 0:
            break
        slots[s["name"]] += 1
        leftover -= 1
    for s in strategies:
        if slots[s["name"]] == 0 and max_positions >= len(strategies):
            slots[s["name"]] = 1
    return slots
