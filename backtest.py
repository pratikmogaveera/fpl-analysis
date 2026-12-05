"""
backtest.py — Retroactive scoring model validation.

For each available GW pair (predict_sheet → actual_sheet), re-runs the full
scoring pipeline on the prediction sheet and compares resulting rankings
against per-GW points (computed as total_points diff between consecutive sheets).

The diff approach is more robust than event_points: it's correct regardless of
when fetch.py ran relative to the GW deadline.

Metrics per position per GW:
  - model_r:      Spearman rank correlation between next_gw_score and actual gw_points
  - baseline_r:   same metric using points_per_game as a naive predictor
  - top-N prec:   % overlap between top-N predicted and top-N actual scorers
  - pts_captured: points scored by top-N picks / points scored by optimal top-N (%)

Usage:
    python backtest.py              # all available GW pairs
    python backtest.py --top 5      # top-N threshold (default 5)
    python backtest.py --gw 14      # single GW only
"""

import argparse

import pandas as pd
from scipy.stats import spearmanr
from tabulate import tabulate

from scoring import (
    POSITION_MASTER,
    PRESEASON_DATA_SHEET,
    prepare_players_df,
    apply_scoring_pipeline,
)


# ── Scoring pipeline ──────────────────────────────────────────────────────────

def score_gw(
    predict_sheet: str,
    next_gw_id: int,
    xl_players: pd.ExcelFile,
    xl_teams: pd.ExcelFile,
    fixtures_df: pd.DataFrame,
) -> pd.DataFrame:
    """
    Runs the full scoring pipeline for a given prediction sheet.

    predict_sheet : GW sheet used as model input (e.g. 'GW3' to predict GW4)
    next_gw_id    : the GW number being predicted (e.g. 4)

    Returns DataFrame with: code, web_name, position, next_gw_score, points_per_game_raw
    points_per_game_raw (before confidence dampening) is used for the baseline Spearman comparison.
    """
    curr_gw_id = next_gw_id - 1

    players_df_raw = pd.read_excel(xl_players, sheet_name=predict_sheet)
    players_df_last_season_raw = pd.read_excel(xl_players, sheet_name=PRESEASON_DATA_SHEET)
    teams_df = pd.read_excel(xl_teams, sheet_name=predict_sheet)

    # Prepare: merge last-season data, cast types, fill nulls, filter status.
    players_df = prepare_players_df(players_df_raw, players_df_last_season_raw, teams_df)

    # Save raw points_per_game before confidence dampening for the naive baseline comparison.
    players_df["points_per_game_raw"] = players_df["points_per_game"]

    # Attach fdr_avg for the predicted GW.
    # Backtest always uses a single-GW FDR window (window=1 equivalent of fdr_avg).
    gw_fixtures = fixtures_df[fixtures_df["event"] == next_gw_id]
    if gw_fixtures.empty:
        players_df["fdr_avg"] = 3  # neutral fallback: no fixture data for this GW
    else:
        home_fdr = gw_fixtures[["team_h", "team_h_difficulty"]].rename(
            columns={"team_h": "team_id", "team_h_difficulty": "fdr_avg"}
        )
        away_fdr = gw_fixtures[["team_a", "team_a_difficulty"]].rename(
            columns={"team_a": "team_id", "team_a_difficulty": "fdr_avg"}
        )
        fdr_map = dict(zip(
            pd.concat([home_fdr, away_fdr])["team_id"],
            pd.concat([home_fdr, away_fdr])["fdr_avg"],
        ))
        players_df["fdr_avg"] = players_df["team"].map(fdr_map).fillna(3.0)

    # Score: fringe filter, minutes_confidence, normalisation, weighted sum.
    players_df = apply_scoring_pipeline(players_df, curr_gw_id)

    return players_df[
        ["code", "web_name", "position", "next_gw_score", "points_per_game_raw"]
    ].dropna(subset=["next_gw_score"])


# ── Metrics ───────────────────────────────────────────────────────────────────

def evaluate(predicted_df: pd.DataFrame, gw_pts_df: pd.DataFrame, top_n: int) -> list[dict]:
    """
    Joins predicted next_gw_score against actual gw_points.
    Returns per-position metrics list.

    gw_pts_df must have columns: code, gw_points
    """
    merged = predicted_df.merge(gw_pts_df, on="code", how="inner")
    merged = merged.dropna(subset=["gw_points"])

    results = []
    for pos in POSITION_MASTER.values():
        pos_df = merged[merged["position"] == pos].copy()
        if len(pos_df) < 2:
            continue

        # Rank — higher score/points = rank 1.
        pos_df["pred_rank"] = pos_df["next_gw_score"].rank(ascending=False, method="min")
        pos_df["actual_rank"] = pos_df["gw_points"].rank(ascending=False, method="min")
        pos_df["ppg_rank"] = pos_df["points_per_game_raw"].rank(ascending=False, method="min")

        # Spearman: model vs actual.
        model_r, model_p = spearmanr(pos_df["pred_rank"], pos_df["actual_rank"])

        # Spearman: naive ppg baseline vs actual.
        # Answers: does the model beat simply ranking by season average?
        base_r, _ = spearmanr(pos_df["ppg_rank"], pos_df["actual_rank"])

        # Top-N precision: overlap between top-N predicted and top-N actual.
        top_predicted = set(pos_df.nsmallest(top_n, "pred_rank")["code"])
        top_actual = set(pos_df.nsmallest(top_n, "actual_rank")["code"])
        overlap = len(top_predicted & top_actual)
        precision = overlap / top_n * 100

        # Points captured: sum of points from top-N picks vs sum of points from optimal top-N.
        # 100% = you picked the perfect top-N. 0% = zero overlap with actual top scorers.
        top_pred_pts = pos_df[pos_df["code"].isin(top_predicted)]["gw_points"].sum()
        top_actual_pts = pos_df[pos_df["code"].isin(top_actual)]["gw_points"].sum()
        pts_captured = (top_pred_pts / top_actual_pts * 100) if top_actual_pts > 0 else 0

        results.append({
            "pos": pos,
            "n": len(pos_df),
            "model_r": round(model_r, 3),
            "baseline_r": round(base_r, 3),
            "vs_base": round(model_r - base_r, 3),
            f"top{top_n}_prec": f"{precision:.0f}%  ({overlap}/{top_n})",
            "pts_captured": f"{pts_captured:.0f}%",
            "p": round(model_p, 3),
        })

    return results


# ── Main ──────────────────────────────────────────────────────────────────────

def main(top_n: int, target_gw: int | None) -> None:
    xl_players = pd.ExcelFile("./data/players_master.xlsx")
    xl_teams = pd.ExcelFile("./data/teams_master.xlsx")
    fixtures_df = pd.read_excel("./data/fixtures_master.xlsx", sheet_name="Fixtures")

    gw_sheets = sorted(
        [s for s in xl_players.sheet_names if s.startswith("GW")],
        key=lambda s: int(s[2:]),
    )
    print(f"Sheets available: {gw_sheets}\n")

    # Build pairs: (predict_sheet, actual_sheet, next_gw_id).
    pairs = []
    for i in range(len(gw_sheets) - 1):
        predict_sheet = gw_sheets[i]
        actual_sheet = gw_sheets[i + 1]
        next_gw_id = int(actual_sheet[2:])
        if target_gw is None or next_gw_id == target_gw:
            pairs.append((predict_sheet, actual_sheet, next_gw_id))

    if not pairs:
        gw_label = f"GW{target_gw}" if target_gw else "any GW"
        print(f"No valid pairs found for {gw_label}. Need two consecutive sheets.")
        return

    all_results = []

    for predict_sheet, actual_sheet, next_gw_id in pairs:
        print(f"{'─' * 68}")
        print(f"Predicting GW{next_gw_id}  │  Input: {predict_sheet}  →  Actual: {actual_sheet}")
        print(f"{'─' * 68}")

        predicted_df = score_gw(predict_sheet, next_gw_id, xl_players, xl_teams, fixtures_df)

        # Per-GW points.
        # Season boundary (GW0->GW1): GW0 total_points holds last season's cumulative
        # totals (not yet reset), so the diff produces garbage. Use event_points instead.
        # All other pairs: total_points diff between consecutive sheets is reliable.
        if predict_sheet == PRESEASON_DATA_SHEET:
            actual_raw = pd.read_excel(xl_players, sheet_name=actual_sheet)[["code", "event_points"]]
            actual_df = actual_raw.rename(columns={"event_points": "gw_points"})
        else:
            prev_pts = pd.read_excel(xl_players, sheet_name=predict_sheet)[["code", "total_points"]]
            curr_pts = pd.read_excel(xl_players, sheet_name=actual_sheet)[["code", "total_points"]]
            gw_pts = prev_pts.merge(curr_pts, on="code", suffixes=("_prev", "_curr"))
            gw_pts["gw_points"] = gw_pts["total_points_curr"] - gw_pts["total_points_prev"]
            actual_df = gw_pts[["code", "gw_points"]]

        results = evaluate(predicted_df, actual_df, top_n)
        for r in results:
            r["gw"] = f"GW{next_gw_id}"

        print(tabulate(results, headers="keys", tablefmt="rounded_outline"))
        print()
        all_results.extend(results)

    # Summary across all evaluated GWs.
    if len(pairs) > 1:
        summary_df = pd.DataFrame(all_results)
        avg = (
            summary_df.groupby("pos")["model_r"]
            .agg(["mean", "min", "max"])
            .round(3)
            .reset_index()
        )
        avg_base = (
            summary_df.groupby("pos")["baseline_r"]
            .mean()
            .round(3)
            .reset_index()
            .rename(columns={"baseline_r": "avg_base_r"})
        )
        summary = avg.merge(avg_base, on="pos")
        summary.columns = ["pos", "avg_model_r", "min_r", "max_r", "avg_base_r"]
        summary["avg_vs_base"] = (summary["avg_model_r"] - summary["avg_base_r"]).round(3)

        print(f"{'═' * 68}")
        print(f"Summary — avg Spearman r across {len(pairs)} GWs")
        print(f"avg_vs_base > 0 means the model beats naive ppg ranking for that position")
        print(f"{'═' * 68}")
        print(tabulate(summary.to_dict("records"), headers="keys", tablefmt="rounded_outline", floatfmt=".3f"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backtest FPL scoring model.")
    parser.add_argument(
        "--top", type=int, default=5,
        help="Top-N threshold for precision and pts-captured metrics (default 5)"
    )
    parser.add_argument(
        "--gw", type=int, default=None,
        help="Evaluate a single GW only (e.g. --gw 14). Omit to run all available GWs."
    )
    args = parser.parse_args()
    main(top_n=args.top, target_gw=args.gw)
