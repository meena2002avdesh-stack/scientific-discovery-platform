# Failure Memory

Record of failed tests — so that the same mistake is not repeated.
Changing criteria after seeing the result is cheating; a new hypothesis
will be pre-registered separately and then tested.

Total records: 11 | Failed: 2

## space-debris-dryrun-2026-12-23 — #22+26 Space Debris Management and Identification

- **Test date:** 2026-12-23
- **Hypothesis:** Congestion, RCS, persistence aur derelict features se bana score (weights 0.35/0.25/0.20/0.20, pehle se tay) derelict LEO objects ko unke <5 km conjunction rate ke hisaab se rank kar sakta hai.
- **Data source:** CelesTrak SATCAT + SOCRATES Plus (public) (https://celestrak.org)
- **Code:** `pilot_space_debris/pilot.py` — `python pilot.py`
- **Locked criteria and result:**
  - Top-decile enrichment: result 1.65 (required >= 2.0) — FAIL
  - Score AUC: result 0.496 (required >= 0.65) — FAIL
  - AUC margin vs altitude-only: result 0.189 (required >= 0.05) — PASS
- **Verdict:** FAIL
- **Summary:** FAIL. 11,691 derelict LEO objects score hue, 172,681 SOCRATES conjunction rows. Enrichment 1.65x (chahiye tha 2.0x), AUC 0.496 (chahiye tha 0.65), margin +0.189 pass. Pehla score formula kamzor nikla. Weights result dekhkar nahi badle gaye. Ye dry run tha; final laptop run 27 Dec ko fresh data se hoga, criteria wahi rahenge.
- **Claims not made:** Operational collision avoidance ka claim kabhi nahi; Score ko true collision probability nahi kahenge
- **Note:** Failure Memory ka pehla record. Naya hypothesis ho to alag se pre-register karke test hoga.

## semiconductor-secom-502525-2026-12-28 — Semiconductor Manufacturing Defects and Yield Prediction (original #96)

- **Test date:** 2026-12-28
- **Hypothesis:** On UCI SECOM, a model retrained with the validation period included beats the static model by AUC margin >= +0.05 with recalibrated AUC >= 0.60, under a 50/25/25 chronological split.
- **Data source:** UCI SECOM (McCann & Johnston, 2008) (https://archive.ics.uci.edu/dataset/179/secom)
- **Code:** `pilot_semiconductor/pilot.py` — `/usr/bin/python3 pilot_semiconductor/pilot.py --split 50,25,25 --result-json flagship_demo_dec28/result.json`
- **Locked criteria and result:**
  - AUC margin (recalibrated - static): result 0.014 (required >= 0.05) — FAIL
  - Recalibrated model AUC: result 0.4788 (required >= 0.6) — FAIL
- **Verdict:** FAIL
- **Summary:** FAIL by locked criteria. Result values: AUC margin (recalibrated - static) = 0.014 (required >= 0.05); Recalibrated model AUC = 0.4788 (required >= 0.6). Experiment result: {"mode": "secom-real", "rows": 1567, "fails": 104, "split": {"train": 783, "validation": 392, "test": 392, "test_fails": 24, "percentages": [50.0, 25.0, 25.0], "train_fails": 67, "validation_fails": 13}, "static_auc": 0.4648, "recalibrated_auc": 0.4788, "margin": 0.014, "criteria": {"min_margin": 0.05, "min_recal_auc": 0.6}, "verdict": "FAIL", "selected_features": [0, 21, 22, 26, 28, 33, 59, 64, 65, 78, 79, 103, 114, 122, 125, 129, 159, 160, 163, 164, 165, 166, 247, 249, 294, 295, 298, 299, 300, 337, 348, 387, 430, 431, 434, 435, 436, 437, 510, 519], "dataset": "UCI SECOM, McCann & Johnston 2008, CC BY 4.0, DOI 10.24432/C54305"}
- **Claims not made:** PASS would mean locked criteria met on this split only, not hypothesis true in general; No fab-ready quality-control claim; No sensor root-cause claim (sensors are anonymised); No modern-fab transfer claim; No business or willingness-to-pay claim; Citation verification checks existence/metadata, not that a paper supports the claim; Originality scores are word matching in a small corpus, not proof of originality
- **Note:** Run by experiment_runner.py from locked plan fingerprint 16c15ccd5500297c934116c908537fe48f03e6169a5dab18508c607585d7741b (locked 2026-12-28). PASS means locked criteria met, not hypothesis true.
