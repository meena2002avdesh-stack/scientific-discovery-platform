#!/usr/bin/env python3
"""Autonomous dataset workflow for the Scientific Discovery Platform.

Owner instruction, 28 December 2026: the platform itself should do the
work when a dataset is uploaded, without a second person running each
step. On a CSV/XLSX upload this module, using only the standard library:

1. summarises cleaning (missing values, duplicates, column types);
2. splits rows into a training part (70%) and an unseen holdout (30%),
   chronologically when a date column exists;
3. detects patterns on the TRAINING part only (correlations, group
   rates / group means, time patterns);
4. drafts a hypothesis from the strongest testable pattern;
5. auto-proposes locked criteria and fingerprints them (SHA-256 over
   the dataset hash, hypothesis, criteria and split configuration)
   BEFORE the holdout is evaluated;
6. checks Failure Memory recall (read-only) before the test;
7. evaluates the holdout once and returns PASS / FAIL / INCONCLUSIVE
   strictly by the locked criteria;
8. can save the result to the local workspace only.

Honest limits, also stated in the UI:
- Patterns are associations, never proof of cause. No causal claim.
- The hypothesis label is Hypothesis; a PASS means the locked criteria
  were met on this holdout, not that the hypothesis is true in general.
- Small samples, tiny groups or too few events give INCONCLUSIVE.
- The official test log, Failure Memory and register are never written
  here. Saving goes to the local workspace only.
"""
import hashlib
import json
import math
import random
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import upload_feature

WORKFLOW_VERSION = "autonomous-v1-dec28"
MAX_ANALYSIS_ROWS = 50000
MAX_NUMERIC_COLUMNS = 60
MISSING_TOKENS = {"", "na", "n/a", "null", "none", "nan", "-", "--", "?"}
TARGET_HINTS = ("label", "target", "result", "outcome", "fail", "pass",
                "defect", "status", "y")
OUTCOME_HINTS = ("duration", "time_min", "minutes", "delay", "cost",
                 "amount", "score", "yield", "rate", "value")
POSITIVE_TOKENS = {"1", "true", "yes", "fail", "failed", "failure",
                   "defect", "defective", "positive", "bad", "breakdown"}
NEGATIVE_TOKENS = {"0", "false", "no", "pass", "passed", "ok", "good",
                   "normal", "negative"}
DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d-%m-%Y", "%d/%m/%Y",
                "%m/%d/%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
                "%d-%m-%Y %H:%M", "%Y-%m-%dT%H:%M:%S")


def _is_missing(value):
    return str(value).strip().lower() in MISSING_TOKENS


def _to_float(value):
    try:
        return float(str(value).strip().replace(",", ""))
    except (ValueError, AttributeError):
        return None


def _to_date(value, column_name=""):
    text = str(value).strip()
    if not text:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    # Excel serial dates (XLSX reader returns raw numbers).
    number = _to_float(text)
    if number is not None and 20000 <= number <= 80000 and re.search(
            r"date|time|day", column_name.lower()):
        return datetime(1899, 12, 30) + timedelta(days=number)
    return None


def parse_dataset(name, data, ext):
    """Return (header, records) with trimmed string values."""
    if ext == ".xlsx":
        rows, _sheets = upload_feature._rows_from_xlsx(data)
    else:
        rows = upload_feature._rows_from_csv(data)
    if not rows:
        raise upload_feature.UploadRefused("No data rows were found in this file.")
    header = [str(c).strip() or f"column_{i + 1}"
              for i, c in enumerate(rows[0])]
    seen = Counter()
    unique_header = []
    for col in header:  # keep duplicate column names addressable
        seen[col] += 1
        unique_header.append(col if seen[col] == 1 else f"{col}_{seen[col]}")
    records = []
    for row in rows[1:]:
        padded = list(row) + [""] * (len(unique_header) - len(row))
        records.append({col: str(padded[i]).strip()
                        for i, col in enumerate(unique_header)})
    return unique_header, records


def column_types(header, records):
    """Infer numeric / date / categorical per column (80% rule)."""
    types = {}
    for col in header:
        values = [r[col] for r in records if not _is_missing(r[col])]
        if not values:
            types[col] = "empty"
            continue
        numeric = sum(1 for v in values if _to_float(v) is not None)
        dates = sum(1 for v in values if _to_date(v, col) is not None)
        if dates >= 0.8 * len(values) and re.search(
                r"date|time|day|month|year", col.lower()):
            types[col] = "date"
        elif numeric >= 0.8 * len(values):
            types[col] = "numeric"
        elif dates >= 0.8 * len(values):
            types[col] = "date"
        else:
            types[col] = "categorical"
    return types


def clean_summary(header, records, types):
    duplicates = len(records) - len({tuple(r[c] for c in header)
                                     for r in records})
    columns = []
    for col in header:
        missing = sum(1 for r in records if _is_missing(r[col]))
        distinct = len({r[col] for r in records if not _is_missing(r[col])})
        columns.append({
            "name": col, "type": types[col], "missing": missing,
            "missing_percent": round(100 * missing / len(records), 1)
            if records else 0.0,
            "distinct": distinct,
            "constant": distinct <= 1,
        })
    return {
        "rows": len(records), "columns": len(header),
        "duplicate_rows": duplicates,
        "columns_detail": columns,
        "note": ("Cleaning is a summary only; the uploaded file is not "
                 "changed. Missing values are excluded analysis by "
                 "analysis, never invented."),
    }


def _binary_value(value):
    token = str(value).strip().lower()
    if token in POSITIVE_TOKENS:
        return 1
    if token in NEGATIVE_TOKENS:
        return 0
    return None


def find_binary_target(header, records, types):
    """A two-valued outcome column, preferring label-like names."""
    candidates = []
    for col in header:
        values = [r[col] for r in records if not _is_missing(r[col])]
        distinct = {v.strip().lower() for v in values}
        if len(distinct) != 2:
            continue
        mapped = [_binary_value(v) for v in values]
        if any(m is None for m in mapped):
            # Two arbitrary values: treat the rarer one as the event,
            # only when the column name looks like an outcome.
            if not any(h in col.lower() for h in TARGET_HINTS):
                continue
            counts = Counter(v.strip().lower() for v in values)
            event = min(counts, key=counts.get)
            mapping = {event: 1}
            for v in distinct:
                mapping.setdefault(v, 0)
            candidates.append((col, mapping))
        else:
            mapping = {v.strip().lower(): _binary_value(v) for v in values}
            candidates.append((col, mapping))
    if not candidates:
        return None, None
    candidates.sort(key=lambda c: (
        0 if any(h in c[0].lower() for h in TARGET_HINTS) else 1,
        header.index(c[0])))
    return candidates[0]


def find_numeric_outcome(header, types, exclude):
    numeric = [c for c in header
               if types[c] == "numeric" and c not in exclude
               and not re.search(r"(^id$|_id$|^id_|serial|index)",
                                 c.lower())]
    if not numeric:
        return None
    for hint in OUTCOME_HINTS:
        for col in numeric:
            if hint in col.lower():
                return col
    return numeric[-1]


def split_records(records, types, header, dataset_sha256, target_col,
                  target_mapping):
    """70/30 split. Chronological with a date column, else seeded."""
    n = len(records)
    date_cols = [c for c in header if types[c] == "date"]
    if date_cols and n >= 20:
        col = date_cols[0]
        order = sorted(range(n), key=lambda i: (
            _to_date(records[i][col], col) or datetime.max, i))
        cut = int(round(0.7 * n))
        train = [records[i] for i in order[:cut]]
        test = [records[i] for i in order[cut:]]
        return train, test, f"chronological by {col} (70/30)"
    seed = 42 + int(dataset_sha256[:8], 16) % 100000
    rng = random.Random(seed)
    if target_col:
        groups = defaultdict(list)
        for i, r in enumerate(records):
            key = target_mapping.get(r[target_col].strip().lower(), "missing")
            groups[key].append(i)
        train_idx, test_idx = [], []
        for idxs in groups.values():
            idxs = list(idxs)
            rng.shuffle(idxs)
            cut = int(round(0.7 * len(idxs)))
            train_idx.extend(idxs[:cut])
            test_idx.extend(idxs[cut:])
    else:
        idxs = list(range(n))
        rng.shuffle(idxs)
        cut = int(round(0.7 * n))
        train_idx, test_idx = idxs[:cut], idxs[cut:]
    return ([records[i] for i in sorted(train_idx)],
            [records[i] for i in sorted(test_idx)],
            f"seeded random split, seed {seed} (70/30)")


def _pearson(xs, ys):
    if len(xs) < 3:
        return None
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs)
                    * sum((y - my) ** 2 for y in ys))
    if den == 0:
        return None
    return num / den


def _auc(scores, labels):
    """Rank AUC with tie handling. labels are 0/1."""
    pos = [s for s, y in zip(scores, labels) if y == 1]
    neg = [s for s, y in zip(scores, labels) if y == 0]
    if not pos or not neg:
        return None
    wins = 0.0
    neg_sorted = sorted(neg)
    import bisect
    for s in pos:
        lo = bisect.bisect_left(neg_sorted, s)
        hi = bisect.bisect_right(neg_sorted, s)
        wins += lo + 0.5 * (hi - lo)
    return wins / (len(pos) * len(neg))


def _group_stats(records, predictor, outcome_fn):
    groups = defaultdict(list)
    for r in records:
        if _is_missing(r[predictor]):
            continue
        value = outcome_fn(r)
        if value is None:
            continue
        groups[r[predictor]].append(value)
    return groups


def detect_patterns(train, header, types, target_col, target_mapping,
                    outcome_col):
    """Testable pattern candidates from the training part only."""
    patterns = []
    n_factor = len(train) / (len(train) + 50) if train else 0

    def add(pattern):
        pattern["strength"] = round(
            min(abs(pattern["effect_normalised"]), 1.5) / 1.5 * n_factor, 4)
        patterns.append(pattern)

    if target_col:
        def outcome(r):
            return target_mapping.get(r[target_col].strip().lower())
        for col in header:
            if col == target_col:
                continue
            if types[col] == "categorical":
                groups = _group_stats(train, col, outcome)
                if not (2 <= len(groups) <= 20):
                    continue
                total = sum(len(v) for v in groups.values())
                events = sum(sum(v) for v in groups.values())
                for value, vals in groups.items():
                    rest_n = total - len(vals)
                    if len(vals) < 10 or rest_n < 10:
                        continue
                    rate = statistics.fmean(vals)
                    rest_rate = (events - sum(vals)) / rest_n
                    diff = rate - rest_rate
                    add({
                        "type": "group_rate", "predictor": col,
                        "group": value, "outcome": target_col,
                        "effect": round(diff, 4),
                        "effect_normalised": diff,
                        "train_group_rate": round(rate, 4),
                        "train_rest_rate": round(rest_rate, 4),
                        "train_group_n": len(vals), "train_rest_n": rest_n,
                        "description": (
                            f"{col} = {value}: event rate {rate:.1%} vs "
                            f"{rest_rate:.1%} for other rows "
                            f"(training n={len(vals)} vs {rest_n})."),
                    })
            elif types[col] == "numeric":
                pairs = [(_to_float(r[col]), outcome(r)) for r in train
                         if not _is_missing(r[col])]
                pairs = [(x, y) for x, y in pairs
                         if x is not None and y is not None]
                if len(pairs) < 30:
                    continue
                auc = _auc([p[0] for p in pairs], [p[1] for p in pairs])
                if auc is None:
                    continue
                direction = 1 if auc >= 0.5 else -1
                add({
                    "type": "numeric_auc", "predictor": col,
                    "outcome": target_col, "direction": direction,
                    "effect": round(max(auc, 1 - auc), 4),
                    "effect_normalised": 2 * abs(auc - 0.5),
                    "train_auc": round(max(auc, 1 - auc), 4),
                    "train_n": len(pairs),
                    "description": (
                        f"{'Higher' if direction > 0 else 'Lower'} {col} "
                        f"is associated with {target_col} events "
                        f"(training AUC {max(auc, 1 - auc):.3f}, "
                        f"n={len(pairs)})."),
                })
    elif outcome_col:
        def outcome(r):
            return _to_float(r[outcome_col]) \
                if not _is_missing(r[outcome_col]) else None
        for col in header:
            if col == outcome_col:
                continue
            if types[col] == "categorical":
                groups = _group_stats(train, col, outcome)
                if not (2 <= len(groups) <= 20):
                    continue
                total = sum(len(v) for v in groups.values())
                all_vals = [v for vals in groups.values() for v in vals]
                if len(all_vals) < 20:
                    continue
                overall_sd = statistics.pstdev(all_vals) or 1.0
                for value, vals in groups.items():
                    rest = [v for k, vs in groups.items() if k != value
                            for v in vs]
                    if len(vals) < 10 or len(rest) < 10:
                        continue
                    diff = statistics.fmean(vals) - statistics.fmean(rest)
                    add({
                        "type": "group_mean", "predictor": col,
                        "group": value, "outcome": outcome_col,
                        "effect": round(diff, 4),
                        "effect_normalised": diff / overall_sd,
                        "train_group_mean": round(statistics.fmean(vals), 4),
                        "train_rest_mean": round(statistics.fmean(rest), 4),
                        "train_group_n": len(vals), "train_rest_n": len(rest),
                        "description": (
                            f"{col} = {value}: mean {outcome_col} "
                            f"{statistics.fmean(vals):.2f} vs "
                            f"{statistics.fmean(rest):.2f} for other rows "
                            f"(training n={len(vals)} vs {len(rest)})."),
                    })
            elif types[col] == "numeric":
                pairs = [(_to_float(r[col]), outcome(r)) for r in train
                         if not _is_missing(r[col])]
                pairs = [(x, y) for x, y in pairs
                         if x is not None and y is not None]
                if len(pairs) < 30:
                    continue
                r_val = _pearson([p[0] for p in pairs],
                                 [p[1] for p in pairs])
                if r_val is None:
                    continue
                add({
                    "type": "correlation", "predictor": col,
                    "outcome": outcome_col,
                    "effect": round(r_val, 4),
                    "effect_normalised": r_val,
                    "train_correlation": round(r_val, 4),
                    "train_n": len(pairs),
                    "description": (
                        f"{col} and {outcome_col} move together "
                        f"(training correlation {r_val:+.3f}, "
                        f"n={len(pairs)})."),
                })
    else:
        numeric = [c for c in header if types[c] == "numeric"][
            :MAX_NUMERIC_COLUMNS]
        for i, col_a in enumerate(numeric):
            for col_b in numeric[i + 1:]:
                pairs = [(_to_float(r[col_a]), _to_float(r[col_b]))
                         for r in train
                         if not _is_missing(r[col_a])
                         and not _is_missing(r[col_b])]
                pairs = [(x, y) for x, y in pairs
                         if x is not None and y is not None]
                if len(pairs) < 30:
                    continue
                r_val = _pearson([p[0] for p in pairs],
                                 [p[1] for p in pairs])
                if r_val is None:
                    continue
                add({
                    "type": "correlation", "predictor": col_a,
                    "outcome": col_b, "effect": round(r_val, 4),
                    "effect_normalised": r_val,
                    "train_correlation": round(r_val, 4),
                    "train_n": len(pairs),
                    "description": (
                        f"{col_a} and {col_b} move together "
                        f"(training correlation {r_val:+.3f}, "
                        f"n={len(pairs)})."),
                })
    patterns.sort(key=lambda p: -p["strength"])
    return patterns


def time_patterns(records, header, types):
    """Monthly counts and trend when a date column exists."""
    date_cols = [c for c in header if types[c] == "date"]
    if not date_cols:
        return None
    col = date_cols[0]
    dates = [d for d in (_to_date(r[col], col) for r in records) if d]
    if len(dates) < 10:
        return None
    monthly = Counter(d.strftime("%Y-%m") for d in dates)
    months = sorted(monthly)
    counts = [monthly[m] for m in months]
    trend = _pearson(list(range(len(counts))), counts) \
        if len(counts) >= 3 else None
    weekday = Counter(d.strftime("%A") for d in dates)
    return {
        "date_column": col,
        "first_date": min(dates).date().isoformat(),
        "last_date": max(dates).date().isoformat(),
        "monthly_counts": {m: monthly[m] for m in months},
        "trend_correlation": round(trend, 4) if trend is not None else None,
        "busiest_weekday": weekday.most_common(1)[0][0],
        "confidence": "Partial",
        "note": "Counts describe this file only; reporting changes can "
                "look like real trends.",
    }


def draft_hypothesis(pattern):
    if pattern["type"] == "group_rate":
        direction = "higher" if pattern["effect"] >= 0 else "lower"
        return (f"Rows with {pattern['predictor']} = {pattern['group']} "
                f"have a {direction} {pattern['outcome']} event rate "
                f"than other rows in unseen holdout data. Association "
                f"only; this does not prove cause.")
    if pattern["type"] == "group_mean":
        direction = "higher" if pattern["effect"] >= 0 else "lower"
        return (f"Rows with {pattern['predictor']} = {pattern['group']} "
                f"have {direction} mean {pattern['outcome']} than other "
                f"rows in unseen holdout data. Association only; this "
                f"does not prove cause.")
    if pattern["type"] == "numeric_auc":
        direction = "Higher" if pattern["direction"] > 0 else "Lower"
        return (f"{direction} {pattern['predictor']} is associated with "
                f"{pattern['outcome']} events in unseen holdout data "
                f"(AUC test). Association only; this does not prove cause.")
    direction = "positive" if pattern["effect"] >= 0 else "negative"
    return (f"{pattern['predictor']} and {pattern['outcome']} keep a "
            f"{direction} correlation in unseen holdout data. "
            f"Association only; this does not prove cause.")


def locked_criteria(pattern):
    """Auto-proposed criteria, fixed before holdout evaluation."""
    base = {"minimum_total_rows": 30, "minimum_holdout_rows": 10}
    if pattern["type"] == "group_rate":
        return {**base, "test": "holdout group event-rate difference",
                "direction": "same as training",
                "minimum_effect": 0.05,
                "minimum_group_rows": 10, "minimum_rest_rows": 10,
                "minimum_holdout_events": 5}
    if pattern["type"] == "group_mean":
        return {**base, "test": "holdout standardised mean difference",
                "direction": "same as training",
                "minimum_effect": 0.20,
                "minimum_group_rows": 10, "minimum_rest_rows": 10}
    if pattern["type"] == "numeric_auc":
        return {**base, "test": "holdout AUC in training direction",
                "minimum_effect": 0.60,
                "minimum_holdout_events": 5,
                "minimum_holdout_non_events": 5}
    return {**base, "test": "holdout correlation",
            "direction": "same sign as training",
            "minimum_effect": 0.20, "minimum_pairs": 30}


def criteria_text(criteria):
    return "; ".join(f"{k} = {v}" for k, v in criteria.items())


def fingerprint(dataset_sha256, hypothesis, criteria, split_note, pattern):
    canonical = json.dumps({
        "workflow": WORKFLOW_VERSION,
        "dataset_sha256": dataset_sha256,
        "hypothesis": hypothesis,
        "criteria": criteria,
        "split": split_note,
        "pattern": {k: pattern.get(k) for k in
                    ("type", "predictor", "group", "outcome", "direction")},
    }, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def failure_recall(hypothesis, file_name, failure_records):
    """Read-only recall check against recorded FAILs. Warns, never blocks."""
    stop = {"with", "from", "that", "this", "than", "other", "rows",
            "unseen", "holdout", "data", "association", "only", "does",
            "prove", "cause", "higher", "lower", "mean", "event",
            "events", "rate", "test", "sample"}
    def tokens(text):
        return {w for w in re.findall(r"[a-z]{4,}", str(text).lower())
                if w not in stop}
    words = tokens(hypothesis) | tokens(file_name)
    matched = []
    for record in failure_records or []:
        verdict = str(record.get("verdict", record.get("result", ""))).upper()
        if verdict != "FAIL":
            continue
        title = str(record.get("title", record.get("hypothesis",
                                                     record.get("id", ""))))
        overlap = words & tokens(title + " " +
                                 str(record.get("hypothesis", "")))
        if len(overlap) >= 2:
            matched.append({"id": record.get("id", ""),
                            "title": title,
                            "matched_words": sorted(overlap)})
    total_fails = sum(
        1 for r in (failure_records or [])
        if str(r.get("verdict", r.get("result", ""))).upper() == "FAIL")
    return {"total_recorded_fails": total_fails, "matched": matched,
            "warning": bool(matched)}


def evaluate_holdout(pattern, criteria, test, target_mapping, total_rows):
    """One holdout evaluation, judged only by the locked criteria."""
    metrics = {"holdout_rows": len(test)}
    if total_rows < criteria["minimum_total_rows"] or \
            len(test) < criteria["minimum_holdout_rows"]:
        return "INCONCLUSIVE", {**metrics, "reason":
                                "Sample too small for the locked criteria."}
    if pattern["type"] == "group_rate":
        def outcome(r):
            return target_mapping.get(r[pattern["outcome"]].strip().lower())
        groups = _group_stats(test, pattern["predictor"], outcome)
        group = groups.get(pattern["group"], [])
        rest = [v for k, vs in groups.items() if k != pattern["group"]
                for v in vs]
        metrics.update({"group_rows": len(group), "rest_rows": len(rest),
                        "holdout_events": int(sum(group) + sum(rest))})
        if len(group) < criteria["minimum_group_rows"] or \
                len(rest) < criteria["minimum_rest_rows"] or \
                metrics["holdout_events"] < criteria["minimum_holdout_events"]:
            return "INCONCLUSIVE", {**metrics, "reason":
                                    "Holdout group/event counts below the "
                                    "locked minimums."}
        diff = statistics.fmean(group) - statistics.fmean(rest)
        metrics.update({"group_rate": round(statistics.fmean(group), 4),
                        "rest_rate": round(statistics.fmean(rest), 4),
                        "effect": round(diff, 4)})
        same_direction = (diff >= 0) == (pattern["effect"] >= 0)
        verdict = "PASS" if same_direction and \
            abs(diff) >= criteria["minimum_effect"] else "FAIL"
        return verdict, metrics
    if pattern["type"] == "group_mean":
        def outcome(r):
            return _to_float(r[pattern["outcome"]]) \
                if not _is_missing(r[pattern["outcome"]]) else None
        groups = _group_stats(test, pattern["predictor"], outcome)
        group = groups.get(pattern["group"], [])
        rest = [v for k, vs in groups.items() if k != pattern["group"]
                for v in vs]
        metrics.update({"group_rows": len(group), "rest_rows": len(rest)})
        if len(group) < criteria["minimum_group_rows"] or \
                len(rest) < criteria["minimum_rest_rows"]:
            return "INCONCLUSIVE", {**metrics, "reason":
                                    "Holdout group counts below the "
                                    "locked minimums."}
        all_vals = group + rest
        sd = statistics.pstdev(all_vals) or 1.0
        diff = statistics.fmean(group) - statistics.fmean(rest)
        standardised = diff / sd
        metrics.update({"group_mean": round(statistics.fmean(group), 4),
                        "rest_mean": round(statistics.fmean(rest), 4),
                        "effect": round(diff, 4),
                        "standardised_effect": round(standardised, 4)})
        same_direction = (diff >= 0) == (pattern["effect"] >= 0)
        verdict = "PASS" if same_direction and \
            abs(standardised) >= criteria["minimum_effect"] else "FAIL"
        return verdict, metrics
    if pattern["type"] == "numeric_auc":
        pairs = [(_to_float(r[pattern["predictor"]]),
                  target_mapping.get(r[pattern["outcome"]].strip().lower()))
                 for r in test if not _is_missing(r[pattern["predictor"]])]
        pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
        events = sum(y for _x, y in pairs)
        metrics.update({"pairs": len(pairs), "holdout_events": int(events),
                        "holdout_non_events": len(pairs) - int(events)})
        if events < criteria["minimum_holdout_events"] or \
                metrics["holdout_non_events"] < \
                criteria["minimum_holdout_non_events"]:
            return "INCONCLUSIVE", {**metrics, "reason":
                                    "Too few holdout events/non-events "
                                    "for the locked criteria."}
        scores = [pattern["direction"] * x for x, _y in pairs]
        auc = _auc(scores, [y for _x, y in pairs])
        metrics.update({"effect": round(auc, 4) if auc is not None else None,
                        "holdout_auc": round(auc, 4) if auc is not None else None})
        if auc is None:
            return "INCONCLUSIVE", {**metrics, "reason": "AUC undefined."}
        return ("PASS" if auc >= criteria["minimum_effect"] else "FAIL"), metrics
    pairs = [(_to_float(r[pattern["predictor"]]),
              _to_float(r[pattern["outcome"]])) for r in test
             if not _is_missing(r[pattern["predictor"]])
             and not _is_missing(r[pattern["outcome"]])]
    pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
    metrics["pairs"] = len(pairs)
    if len(pairs) < criteria["minimum_pairs"]:
        return "INCONCLUSIVE", {**metrics, "reason":
                                "Too few holdout pairs for the locked "
                                "criteria."}
    r_val = _pearson([p[0] for p in pairs], [p[1] for p in pairs])
    if r_val is None:
        return "INCONCLUSIVE", {**metrics, "reason": "Correlation undefined."}
    metrics.update({"effect": round(r_val, 4),
                    "holdout_correlation": round(r_val, 4)})
    same_sign = (r_val >= 0) == (pattern["effect"] >= 0)
    verdict = "PASS" if same_sign and \
        abs(r_val) >= criteria["minimum_effect"] else "FAIL"
    return verdict, metrics


def run_autonomous(name, data, ext, failure_records=None):
    """Full autonomous run for one CSV/XLSX upload. Returns a dict."""
    dataset_sha256 = upload_feature.sha256_hex(data)
    header, records = parse_dataset(name, data, ext)
    sampled = False
    if len(records) > MAX_ANALYSIS_ROWS:
        rng = random.Random(42)
        records = [records[i] for i in sorted(
            rng.sample(range(len(records)), MAX_ANALYSIS_ROWS))]
        sampled = True
    types = column_types(header, records)
    summary = clean_summary(header, records, types)
    target_col, target_mapping = find_binary_target(header, records, types)
    outcome_col = None if target_col else find_numeric_outcome(
        header, types, exclude=set())
    train, test, split_note = split_records(
        records, types, header, dataset_sha256, target_col, target_mapping)
    patterns = detect_patterns(train, header, types, target_col,
                               target_mapping, outcome_col)
    result = {
        "workflow": WORKFLOW_VERSION,
        "file_name": name,
        "dataset_sha256": dataset_sha256,
        "clean_summary": summary,
        "column_types": types,
        "target_column": target_col,
        "outcome_column": outcome_col,
        "split": {"note": split_note, "train_rows": len(train),
                  "holdout_rows": len(test)},
        "patterns": patterns[:5],
        "time_patterns": time_patterns(records, header, types),
        "sampled_for_analysis": sampled,
        "confidence": "Partial",
        "limitations": [
            "Patterns are associations found in this file, not proof of cause.",
            "Pattern search on the training part can still pick a chance "
            "pattern; the holdout verdict is one test, not final proof.",
            "Missing values are excluded, never invented; column meanings "
            "are taken from the file as-is.",
            "Result is saved to the local workspace only; the official "
            "test log and Failure Memory are not written.",
        ],
    }
    if not patterns:
        result.update({
            "hypothesis": None, "criteria": None, "fingerprint": None,
            "verdict": "INCONCLUSIVE",
            "test_metrics": {"reason": "No testable pattern met the "
                                       "minimum training counts."},
            "recall": failure_recall("", name, failure_records),
        })
        return result
    pattern = patterns[0]
    hypothesis = draft_hypothesis(pattern)
    criteria = locked_criteria(pattern)
    # Lock first: fingerprint is computed before holdout evaluation.
    locked_at = datetime.now(timezone.utc).isoformat()
    print_fingerprint = fingerprint(dataset_sha256, hypothesis, criteria,
                                    split_note, pattern)
    recall = failure_recall(hypothesis, name, failure_records)
    verdict, metrics = evaluate_holdout(pattern, criteria, test,
                                        target_mapping, len(records))
    result.update({
        "chosen_pattern": pattern,
        "hypothesis": hypothesis,
        "hypothesis_confidence": "Hypothesis",
        "criteria": criteria,
        "criteria_text": criteria_text(criteria),
        "fingerprint": print_fingerprint,
        "locked_at_utc": locked_at,
        "recall": recall,
        "verdict": verdict,
        "test_metrics": metrics,
        "verdict_note": ("PASS = locked criteria met on this holdout; "
                         "FAIL = criteria not met; INCONCLUSIVE = sample "
                         "too small. None of these proves cause."),
    })
    return result


def save_to_workspace(result, workspace_path=None):
    """Save one autonomous result to the local workspace (deduplicated).

    Returns (entry, created). Never writes the official test log or
    Failure Memory.
    """
    import workspace_feature
    path = workspace_path or workspace_feature.WORKSPACE_FILE
    data = workspace_feature.load_workspace(path)
    fingerprint_value = result.get("fingerprint")
    for entry in data["tests"]:
        if fingerprint_value and \
                entry.get("autonomous_fingerprint") == fingerprint_value:
            return entry, False
    metrics = result.get("test_metrics") or {}
    summary = (f"Autonomous workflow {result.get('workflow')}: "
               f"verdict {result.get('verdict')}; "
               f"train {result['split']['train_rows']} / holdout "
               f"{result['split']['holdout_rows']}; metrics {metrics}")
    entry = workspace_feature.add_test_record(
        data,
        problem=f"Autonomous dataset test: {result.get('file_name', '')}",
        hypothesis=result.get("hypothesis") or
        "No testable pattern found (INCONCLUSIVE).",
        locked_criteria=result.get("criteria_text") or
        "No criteria locked: no testable pattern met minimum counts.",
        verdict=result.get("verdict", "INCONCLUSIVE"),
        dataset_name=result.get("file_name", ""),
        dataset_sha256=result.get("dataset_sha256", ""),
        result_summary=summary)
    if entry is None:
        return None, False
    entry["autonomous_fingerprint"] = fingerprint_value
    entry["autonomous_metrics"] = metrics
    entry["recall_warning"] = bool(
        (result.get("recall") or {}).get("warning"))
    workspace_feature.save_workspace(data, path)
    return entry, True
