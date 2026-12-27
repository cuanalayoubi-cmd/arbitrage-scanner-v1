# Arbitrage Scanner v2 (paper-only)

## What it does
- Uses OddsPapi v4 as its odds-data provider.
- Loads the sport catalogue dynamically from `/v4/sports`; sports shown depend on the API key's plan and current feed coverage.
- Currently published catalogue includes football, basketball, tennis, baseball, American football, ice hockey, esports, table tennis, darts, cricket, volleyball, rugby, handball, MMA, boxing and other sports. A sport is scanned only when the API returns fixtures and odds for it.
- Scans only two-outcome full-match winner/moneyline markets. Three-way 1X2 markets with a draw and player props are excluded.
- Calculates theoretical cross-bookmaker return:
  `R = (1 / (1/o1 + 1/o2) - 1) * 100`
- No bet placement, account automation, or staking recommendation.

## Streamlit Cloud setup
1. Open the app in Streamlit Community Cloud.
2. Open **Manage app / Settings → Secrets**.
3. Add the following TOML line, replacing the placeholder with your own OddsPapi v4 key:
   `ODDSPAPI_API_KEY = "YOUR_PRIVATE_KEY"`
4. Save. Streamlit restarts the app. Do not send the key in chat or commit it to GitHub.
5. The app should load the OddsPapi sport catalogue. If the key is missing, it displays the exact Secrets setting needed.

The app also accepts `ODDSPAPI_KEY` as a compatibility alias. Environment variables can be used for local hosting.

## API usage and caching
- OddsPapi v4 is a REST polling API, not a WebSocket live stream.
- Sports and market catalogues are cached for 24 hours; fixtures for 10 minutes; fixture odds for 15 minutes by default.
- To protect API quota, the scan defaults to the upcoming 36 hours, three fixtures per selected sport, and a hard maximum of 30 fixture-odds requests per scan. Change `MAX_FIXTURES_PER_SCAN` only after checking your plan's quota.
- Each fixture odds request consumes quota. Select fewer sports / fewer fixtures if your plan is limited.
- The manual refresh button clears fixture and odds caches. It does not bypass provider rate limits.
- The app does not currently query the account endpoint to infer plan limits.

## Operator eligibility / legal guardrail
`operator_allowlist.json` is intentionally empty. An operator is considered only when its key is present in all three lists:
- `allowed_bookmakers`
- `eligibility_verified`
- `settlement_verified`

Only add an operator after independently confirming its current licence for the user's actual physical jurisdiction, account eligibility at that location, account ownership, and matching market/settlement rules. Residence in the Netherlands does not establish eligibility while physically in Belgium or another country. Feed availability is not evidence of legal eligibility.

## Freshness and limitations
- The scanner requires both bookmaker-reported and API-observed timestamps, checks that observed updates are recent, and checks the bookmaker timestamp gap.
- Timestamps do not prove that both prices were simultaneously executable or accepted for a particular account.
- OddsPapi plan coverage can differ by sport, bookmaker, market, and account tier. The app reports no match when data is missing; it does not fabricate odds.
- Some sports may have no two-outcome full-match winner market in the selected window.
- This is paper research only, not a betting service. Never treat displayed theoretical differences as actionable bets.
