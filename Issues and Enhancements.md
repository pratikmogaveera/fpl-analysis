  Issues and Enhancements
  
  1. Missing fdr_avg in export columns (Bug)
  
  The rec_cols (used for display) includes fdr_avg, but rec_export_cols doesn't. The markdown report shows only single-GW fdr, while the display shows
  both. This is inconsistent when GAMEWEEK_WINDOW > 1.
  
  2. price_change_percent missing from export (Minor)
  
  The display format handles price_change_percent, and it's in rec_cols, but it's not in rec_export_cols — so the markdown report doesn't show price
  momentum data.
  
  3. Hardcoded CBC path (Portability issue)
  
  prob.solve(COIN_CMD(msg=False, path="/opt/homebrew/bin/cbc"))
  
  This hardcodes your M1 Mac Homebrew path. Anyone on Linux or Intel Mac will get an error. Better to let PuLP find the solver automatically or check if
  path exists first.
  
  4. No fallback when CBC not installed
  
  If CBC isn't available, the notebook crashes. Could add a fallback to PuLP's built-in solver.
  
  5. Duplicate code for DataFrame formatting in export
  
  Each position loop repeats the same apply(lambda x: f'£{x:.1f}') formatting. Could extract a helper function.
  
  6. Missing fdr_avg formatting in rec_export_cols
  
  Even if you add fdr_avg to export cols, the formatting block doesn't handle it — it would export as raw float.



    
  Potential Enhancements
  
  1. Captain Picks Section
  
  You have next_gw_score but captaincy is a different decision — you want the highest ceiling, not just the best expected value. Could add:
  - Top 5 captain picks with ep_next × 2 projection
  - Maybe a "captaincy score" that weights explosive potential (threat, ict_index) higher than consistency
  
  2. Value Picks / Budget Enablers
  
  Players who score well relative to their price — useful when you need to free up funds. You have points_per_euro but it's backward-looking. Could
  compute:
  - score_per_million = next_gw_score / cost
  - Surface top 5 per position under £5.5m or £6.0m
  
  3. Transfer Suggestions
  
  Compare your current squad against recommendations:
  - "Players in your team ranking outside top 10 at their position"
  - "Better alternatives at similar price point"
  - Requires my_team_players to be populated
  
  4. Fixture Swing Analysis
  
  Players whose FDR improves significantly over the next N gameweeks vs current GW:
  - fdr_swing = fdr_current - fdr_avg_next_5
  - Useful for planning transfers ahead
  
  5. Form Trajectory
  
  Is a player trending up or down? Compare recent form to season average:
  - form_trend = form - points_per_game
  - Positive = hot streak, negative = cooling off
  
  6. Ownership Risk / EO Analysis
  
  For head-to-head or rank protection:
  - High ownership + low score = "sell candidate" (everyone has them, they're blanking)
  - Low ownership + high score = true differential (you already have this)