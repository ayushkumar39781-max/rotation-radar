# Rotation Radar — India

A static dashboard for end-of-day sector and theme rotation using the official NSE main-board equity universe (EQ/BE/BZ/BL series), supplemented by broad Nifty index constituents.

## Automatic refresh
GitHub Actions is scheduled for 18:00 India time on weekdays (12:30 UTC), with a manual **Run workflow** option. It downloads the latest Nifty 500 constituent/industry CSV and daily adjusted prices, calculates the dashboard metrics, commits `data/rotation.json`, and deploys the site to GitHub Pages.

## Data caveats
- Universe: official NSE equity master (EQ/BE/BZ/BL series), supplemented by Nifty 500 and other broad-market Nifty constituent CSVs. Nifty-provided industry labels are retained; other NSE-listed names currently appear under Unclassified until a dependable industry map is available.
- Daily prices: Yahoo Finance via yfinance; unofficial, not an exchange-authorized feed. It can be delayed, incomplete, rate-limited or change format.
- Themes are heuristic overlapping baskets inferred from company names and industry labels; they are not official NSE thematic indices.
- No data is fabricated. The pipeline fails rather than publishing an empty/partial snapshot when key source data is unavailable.

## Metrics
- Returns: median constituent adjusted-close return over 1, 5, 21 and 63 trading sessions.
- Breadth: percent of available constituents above 20-session and 50-session simple moving averages.
- Breadth change: latest breadth minus breadth five sessions earlier.
- Relative strength: group median 1-month return minus Nifty 500 1-month return.
- Rotation score: 45% 1-month relative strength + 25% 1-week return + 30% normalized 50-DMA breadth.

Signals use transparent thresholds in `scripts/build_rotation.py`; they are screening labels, not trade recommendations.

## Enable website
In repository Settings → Pages, set **Build and deployment → Source** to **GitHub Actions**. Then open Actions → Refresh Rotation Radar → Run workflow. The site will be published at:
https://ayushkumar39781-max.github.io/rotation-radar/

If scheduled runs fail, inspect the latest Actions run. This free-data setup is best-effort and does not guarantee a refresh on every trading day.
