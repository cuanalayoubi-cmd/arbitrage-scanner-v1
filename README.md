# Arbitrage Scanner v1 (paper-only)

## What it does
- Streamlit dashboard for basketball and tennis markets available in The Odds API's active sports catalogue.
- UI refreshes every 30 seconds.
- Odds are cached for 30 minutes by default to protect API quota.
- Only `h2h` markets with exactly two outcomes are considered.
- Cross-bookmaker theoretical return is calculated as:
  `R = (1 / (1/o1 + 1/o2) - 1) * 100`
- No bet placement, no account automation, no staking recommendation.

## Important provider coverage limitation
The provider's current published sports catalogue lists basketball and tennis, but does not list darts or table tennis. Those two categories remain visible as unsupported and are not fabricated. A second data provider/adapter will be needed to cover them.

## Install
1. Install Python 3.10+.
2. Extract this folder.
3. In a terminal inside the folder:
   `python -m venv .venv`
   Activate it, then:
   `pip install -r requirements.txt`
4. Copy `.env.example` to `.env` and add your API key as `ODDS_API_KEY`.
5. Run:
   `streamlit run app.py`

## API key
Get an API key from https://the-odds-api.com/. Do not send the key in chat or commit it to source control.

## Polling and quota
The UI refresh interval is 30 seconds. Provider polling is intentionally 30 minutes by default. Do NOT set provider polling to 30 seconds on a small/free quota: one request per sport key per region/market consumes quota. Choose only the leagues you need and check the response quota headers.

## Legal/operator allowlist
`operator_allowlist.json` is intentionally empty. Add bookmaker keys only after independently verifying:
- the operator is currently licensed for the user's actual physical jurisdiction;
- the user's own account is eligible at their actual physical location (residence alone is insufficient);
- the account belongs to the user;
- both operators use matching market and settlement rules (including overtime/draw treatment).

The bookmaker key must be present in all three lists: `allowed_bookmakers`, `eligibility_verified`, and `settlement_verified`. All three lists are intentionally empty by default. Never add an operator based only on feed availability or odds presence.

Even when a bookmaker is allowlisted, the app still labels a candidate unverified unless the update timestamps are within the configured gap and both bookmaker keys are in the settlement-verified list. The timestamps do not prove that the prices were simultaneously executable. Treat all output as paper research only.

## Known limitations in v1
- API bookmaker catalogue and country availability need separate legal verification.
- Settlement rules are not supplied/verified by this app.
- A 30-second screen refresh does not mean the underlying odds are 30 seconds fresh.
- Darts and table-tennis are detected dynamically only if the provider publishes active sport keys for them; otherwise they remain unsupported and no matches are fabricated.
- Event matching uses provider event IDs within a single sport feed.
