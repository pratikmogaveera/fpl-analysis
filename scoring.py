"""
scoring.py — Single source of truth for the FPL scoring pipeline.

Shared by fpl_analysis.ipynb and backtest.py. Any change to weights,
column lists, or pipeline logic is made here only.

Public API
----------
Constants:
    POSITION_MASTER, PLAYERS_NUMERIC_COLUMNS, PLAYERS_NORMALIZATION_COLUMNS,
    INVERTED_NORMALIZATION_COLUMNS, CONFIDENCE_DAMPENED_COLUMNS,
    PRESEASON_DATA_SHEET,
    GKP_WEIGHTS, DEF_WEIGHTS, MID_WEIGHTS, FWD_WEIGHTS, POSITION_WEIGHTS

Functions:
    get_season_weights(gws_played) -> tuple[float, float, float]
    prepare_players_df(players_df_raw, players_df_last_season_raw, teams_df) -> pd.DataFrame
    apply_scoring_pipeline(players_df, curr_gw_id) -> pd.DataFrame
"""

import pandas as pd

# ── Position mapping ───────────────────────────────────────────────────────────

POSITION_MASTER: dict[int, str] = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}

# ── Column lists ───────────────────────────────────────────────────────────────

# FPL API returns these as strings — cast to float before any numeric operation.
PLAYERS_NUMERIC_COLUMNS: list[str] = [
    "form",
    "points_per_game",
    "ep_next",
    "influence",
    "creativity",
    "threat",
    "ict_index",
    "value_form",
    "value_season",
    "selected_by_percent",
    "expected_goals",
    "expected_assists",
    "expected_goal_involvements",
    "expected_goals_conceded",
    "clean_sheets_per_90",
    "saves_per_90",
    "ppg_last",
    "defensive_contribution_per_90",
    "price_change_percent",
]

# Columns min-max normalised before scoring.
PLAYERS_NORMALIZATION_COLUMNS: list[str] = [
    "form",
    "points_per_game",
    "ep_next",
    "fdr_avg",
    "ict_index",
    "influence",
    "expected_goal_involvements",
    "expected_goals",
    "chance_of_playing_next_round",
    "clean_sheets_per_90",
    "saves_per_90",
    "threat",
    "ppg_last",
    "defensive_contribution_per_90",
]

# Inverted during normalisation: lower raw value = better for the player.
INVERTED_NORMALIZATION_COLUMNS: frozenset[str] = frozenset({"fdr_avg", "saves_per_90"})

# Dampened by minutes_confidence before normalisation to prevent small-sample inflation.
CONFIDENCE_DAMPENED_COLUMNS: list[str] = [
    "clean_sheets_per_90",
    "saves_per_90",
    "defensive_contribution_per_90",
    "points_per_game",
    "form",
]

# Sheet name of the pre-season bootstrap snapshot — used as the last-season data source.
PRESEASON_DATA_SHEET: str = "GW0"

# ── Scoring weights ────────────────────────────────────────────────────────────
#
# Each position dict sums to 0.80. The remaining 0.20 is the season-aware
# consistency signal (ppg_last + ppg_current + form), blended at scoring time
# via get_season_weights() and merged in apply_scoring_pipeline().
#
# Weights last retuned at GW13 based on per-position correlation analysis.
# Run `python explore.py --save` to regenerate heatmaps before retuning.

GKP_WEIGHTS: dict[str, float] = {
    "ep_next":                    0.450,  # bumped 0.20→0.45; forward-looking, independent of PPG
    "fdr_avg":                    0.050,
    "chance_of_playing_next_round": 0.025,
    "clean_sheets_per_90":        0.150,  # cut 0.40→0.15; was double-counting team quality already in PPG
    "saves_per_90":               0.125,  # inverted + dampened; inversion justified (corr −0.16→−0.38)
}  # sum = 0.80
# GW14 retune: backtest avg_vs_base = -0.026 over 14 GWs — model underperforming naive PPG.
# Root cause: clean_sheets_per_90 at 0.40 proxied team quality, which PPG already captures.
# Fix found via backtest sweep: shift 0.25 from clean_sheets_per_90 → ep_next.
# Tested 0.20/0.35/0.45/0.55 for ep_next — 0.45 is optimal (avg_vs_base -0.026→-0.012).
# GW14 retune: backtest avg_vs_base = -0.026 over 14 GWs — model underperforming naive PPG.
# Root cause: clean_sheets_per_90 at 0.40 proxies team quality, which PPG already captures.
# Fix: shift 0.25 from clean_sheets_per_90 → ep_next (forward-looking, not correlated with PPG).

DEF_WEIGHTS: dict[str, float] = {
    "ep_next":                       0.250,  # cut 0.35→0.25; corr dropped 0.91→0.66 by GW13
    "fdr_avg":                       0.050,
    "chance_of_playing_next_round":  0.025,
    "ict_index":                     0.075,  # corr 0.61→0.68; keep
    "influence":                     0.075,  # corr 0.59→0.54; keep
    "defensive_contribution_per_90": 0.150,  # bumped 0.10→0.15; corr grew 0.19→0.30
    "clean_sheets_per_90":           0.175,  # bumped 0.125→0.175; holds strong at 0.70
}  # sum = 0.80

MID_WEIGHTS: dict[str, float] = {
    "ep_next":                       0.150,  # cut 0.275→0.15; biggest drop of any position: 0.96→0.62
    "fdr_avg":                       0.050,
    "chance_of_playing_next_round":  0.025,
    "ict_index":                     0.175,  # bumped 0.11→0.175; corr grew 0.83→0.87
    "influence":                     0.175,  # bumped 0.11→0.175; dominant signal, holds at 0.90
    "defensive_contribution_per_90": 0.025,  # cut 0.10→0.025; collapsed to noise by GW13 (0.22→0.02)
    "expected_goal_involvements":    0.200,  # bumped 0.13→0.20; corr grew 0.67→0.77
}  # sum = 0.80

FWD_WEIGHTS: dict[str, float] = {
    "ep_next":                    0.175,  # cut 0.25→0.175; corr dropped 0.98→0.75 by GW13
    "fdr_avg":                    0.050,
    "chance_of_playing_next_round": 0.025,
    "threat":                     0.200,  # bumped 0.15→0.20; corr grew significantly 0.64→0.88
    "ict_index":                  0.275,  # bumped 0.25→0.275; strongest FWD signal at GW13 (0.96)
    "expected_goals":             0.075,  # keep; corr grew 0.62→0.78 but correlated with ict/threat
}  # sum = 0.80

POSITION_WEIGHTS: dict[str, dict[str, float]] = {
    "GKP": GKP_WEIGHTS,
    "DEF": DEF_WEIGHTS,
    "MID": MID_WEIGHTS,
    "FWD": FWD_WEIGHTS,
}


# ── Season-aware blend ─────────────────────────────────────────────────────────

def get_season_weights(gws_played: int) -> tuple[float, float, float]:
    """
    Returns (ppg_last_w, ppg_current_w, form_w) based on how many GWs have been played.

    The three values sum to 1.0. They determine how the shared 0.20 consistency
    budget (in each position dict) is split between:
      - ppg_last:    last-season points_per_game from GW0 snapshot (stable baseline)
      - ppg_current: current-season running average (builds up over the season)
      - form:        rolling recent-GW average (noisy early, reactive and accurate late)

    Blend progression:
      GWs played  | ppg_last | ppg_current | form
      ------------|----------|-------------|------
      0 (pre-season) | 1.00  |    0.00     | 0.00
      1–3            | 0.70  |    0.20     | 0.10
      4–6            | 0.40  |    0.30     | 0.30
      7–10           | 0.10  |    0.40     | 0.50
      11+            | 0.00  |    0.45     | 0.55
    """
    if gws_played < 1:
        return 1.0, 0.0, 0.0
    elif gws_played < 4:
        return 0.7, 0.2, 0.1
    elif gws_played < 7:
        return 0.4, 0.3, 0.3
    elif gws_played < 11:
        return 0.1, 0.4, 0.5
    else:
        return 0.0, 0.45, 0.55


# ── Data preparation ───────────────────────────────────────────────────────────

def prepare_players_df(
    players_df_raw: pd.DataFrame,
    players_df_last_season_raw: pd.DataFrame,
    teams_df: pd.DataFrame,
) -> pd.DataFrame:
    """
    Cleans and enriches the raw players DataFrame in preparation for scoring.

    Does NOT apply the fringe filter, minutes_confidence, normalisation, or
    scoring — those are handled by apply_scoring_pipeline(). The caller is
    responsible for computing and attaching fdr_avg before calling that function.

    Steps
    -----
    1. Merge last-season ppg and minutes from the GW0 snapshot.
       Uses 'code' (permanent player ID) rather than 'id' (can change each season).
       Players with no GW0 entry (new signings, promoted clubs) default to ppg_last=0.
    2. Derive full_name, position (readable string), and team_name.
    3. Cast FPL string-encoded numerics to float (coercing bad values to NaN).
    4. Fill known nulls:
         - chance_of_playing_next_round: null means no injury concern → 100
         - ep_next: null pre-season → 0
    5. Drop unselecteable players (status s=suspended, u=unavailable/left club).

    Parameters
    ----------
    players_df_raw :
        Raw elements DataFrame from the current GW sheet (pd.read_excel output).
    players_df_last_season_raw :
        Raw elements DataFrame from the PRESEASON_DATA_SHEET (GW0) snapshot.
    teams_df :
        Teams DataFrame from the current GW sheet — used to map team IDs to names.

    Returns
    -------
    pd.DataFrame
        Clean, enriched players DataFrame ready for fdr_avg attachment and scoring.
    """
    players_df = players_df_raw.copy()

    # --- Merge last-season data from GW0 ---
    last_season_lookup = (
        players_df_last_season_raw[["points_per_game", "minutes", "code"]]
        .rename(columns={"points_per_game": "ppg_last", "minutes": "minutes_last"})
    )
    players_df = players_df.merge(last_season_lookup, on="code", how="left")
    players_df["ppg_last"] = players_df["ppg_last"].fillna(0)
    players_df["minutes_last"] = players_df["minutes_last"].fillna(0)

    # --- Readable derived columns ---
    players_df["full_name"] = players_df["first_name"] + " " + players_df["second_name"]
    players_df["position"] = players_df["element_type"].map(POSITION_MASTER)
    team_id_to_name = dict(zip(teams_df["id"], teams_df["name"]))
    players_df["team_name"] = players_df["team"].map(team_id_to_name)

    # --- Cast string-encoded numerics to float ---
    for col in PLAYERS_NUMERIC_COLUMNS:
        if col in players_df.columns:
            players_df[col] = pd.to_numeric(players_df[col], errors="coerce")

    # --- Fill known nulls ---
    players_df["chance_of_playing_next_round"] = (
        players_df["chance_of_playing_next_round"].fillna(100)
    )
    players_df["ep_next"] = players_df["ep_next"].fillna(0)

    # --- Drop unselecteable players ---
    # a=available, i=injured (chance_of_playing set), d=doubtful (chance_of_playing set)
    # s=suspended, u=unavailable/left club — excluded from all analysis.
    players_df = players_df[players_df["status"].isin(["a", "i", "d"])]

    return players_df


# ── Scoring pipeline ───────────────────────────────────────────────────────────

def apply_scoring_pipeline(
    players_df: pd.DataFrame,
    curr_gw_id: int,
) -> pd.DataFrame:
    """
    Applies the full scoring pipeline and returns a scored DataFrame.

    The caller must have already:
      - Run prepare_players_df() on the raw data.
      - Attached an 'fdr_avg' column (single-GW or multi-GW window average FDR).

    Steps
    -----
    1. Fringe player filter: exclude players with no meaningful PL evidence.
    2. minutes_confidence: compute per-player dampening multiplier.
    3. Confidence dampening: scale CONFIDENCE_DAMPENED_COLUMNS by multiplier
       before normalisation to prevent small-sample outliers inflating scores.
    4. Min-max normalisation of all PLAYERS_NORMALIZATION_COLUMNS.
       INVERTED_NORMALIZATION_COLUMNS are flipped (1 - normalised_value) so that
       lower raw values (easier fixture, fewer saves = good defence) score higher.
       Guard: if all values are identical (e.g. form = 0.0 pre-season), every
       player scores 0.0 on that factor rather than producing NaN.
    5. Season-aware consistency blend via get_season_weights().
    6. Position-specific weighted sum → next_gw_score.

    Parameters
    ----------
    players_df :
        Output of prepare_players_df() with fdr_avg column attached by the caller.
    curr_gw_id :
        Number of gameweeks already played. 0 = pre-season.

    Returns
    -------
    pd.DataFrame
        Input DataFrame extended with: minutes_confidence, *_norm columns,
        and next_gw_score.
    """
    # --- Fringe player filter ---
    # Requires either current-season evidence (proportional to GWs played)
    # or last-season evidence (at least ~19 games = half a season).
    # Pre-season (curr_gw_id=0): current minutes = 0 for all, so right side alone decides.
    players_df = players_df[
        (players_df["minutes"] > curr_gw_id * 50)
        | (players_df["minutes_last"] > 19 * 90)
    ]

    # Defragment memory before adding many new columns (avoids pandas PerformanceWarning).
    players_df = players_df.copy()

    # --- minutes_confidence ---
    # Formula: minutes_played / (gws_played × 90), capped at 1.0.
    # A player who played every minute gets 1.0 (full trust).
    # Pre-season guard: use 38 × 90 as denominator to avoid division by zero.
    confidence_denominator = curr_gw_id * 90 if curr_gw_id > 0 else 38 * 90
    players_df["minutes_confidence"] = (
        players_df["minutes"] / confidence_denominator
    ).clip(upper=1.0)

    # ppg_last uses last-season minutes with a full-season denominator —
    # current-season minutes are irrelevant for a stat that reflects last season.
    ppg_last_confidence = (players_df["minutes_last"] / (38 * 90)).clip(upper=1.0)
    players_df["ppg_last"] = players_df["ppg_last"] * ppg_last_confidence

    for col in CONFIDENCE_DAMPENED_COLUMNS:
        if col in players_df.columns:
            players_df[col] = players_df[col] * players_df["minutes_confidence"]

    # --- Min-max normalisation ---
    for col in PLAYERS_NORMALIZATION_COLUMNS:
        if col not in players_df.columns:
            continue
        col_min = players_df[col].min()
        col_max = players_df[col].max()
        value_range = col_max - col_min if col_max != col_min else 1
        normalised = (players_df[col] - col_min) / value_range
        if col in INVERTED_NORMALIZATION_COLUMNS:
            players_df[f"{col}_norm"] = 1 - normalised
        else:
            players_df[f"{col}_norm"] = normalised

    # --- Season-aware consistency blend ---
    ppg_last_w, ppg_current_w, form_w = get_season_weights(curr_gw_id)
    consistency_weights: dict[str, float] = {
        "ppg_last":        0.20 * ppg_last_w,   # last-season ppg from GW0 snapshot
        "points_per_game": 0.20 * ppg_current_w, # current-season running average
        "form":            0.20 * form_w,         # rolling recent-GW average
    }

    # --- Position-specific weighted sum → next_gw_score ---
    # Each position dict (0.80) + consistency_weights (0.20) = 1.0 total.
    for position, position_weights in POSITION_WEIGHTS.items():
        combined_weights = {**position_weights, **consistency_weights}
        position_mask = players_df["position"] == position
        players_df.loc[position_mask, "next_gw_score"] = sum(
            players_df.loc[position_mask, f"{col}_norm"] * weight
            for col, weight in combined_weights.items()
            if f"{col}_norm" in players_df.columns
        )

    return players_df
