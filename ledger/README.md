# StaySuite Ledger

The resort's accounting system: double-entry general ledger, HMS day import, cash book and bank
reconciliation, sales ledger (company accounts), purchase ledger with payment approvals, VAT and WHT,
month-end close and reports. It runs on its own server and database with its own logins; the HMS can
only hand it a day package.

Design: [StaySuite Ledger — Accounting Package Design](https://claude.ai/artifact/EFMEqXKmet47ezbk8837uZ).
This is **Phase 1**. Budgets, fixed assets, automatic deferred-income release, stock and payroll follow.

## Try it with the HMS demo

From the repository root (Windows PowerShell, one line at a time):

    py -3.13 -m venv .venv
    .\.venv\Scripts\Activate.ps1
    python -m pip install -r pms\requirements.txt -r staysuite-connect\requirements.txt -r ledger\requirements.txt
    python pms\scripts\demo.py

* HMS: http://127.0.0.1:8000 (manager / demo-password)
* Ledger: http://127.0.0.1:8100 (fc, accountant, ap, credit, gm, ceo, auditor / demo-password)

Then: HMS **Today > Run night audit**, HMS **Reports > Close day and send to Accounts**, and in the
ledger sign in as `accountant`, open **Today > Review**, check the journal and press **Post this day**.

## How the day reaches the books

1. The duty manager runs the night audit, checks the HMS daily report and presses **Send**.
2. The HMS signs the package (HMAC-SHA256) and posts it to `POST /api/hms/v1/days`.
   If the network is down: **Download signed day file** in the HMS, **HMS days > Upload** in the ledger.
3. The accountant reviews it: the journal it will post, VAT split out, company accounts it will bill,
   and anything that blocks it (an unmapped HMS code, a missing earlier day, a closed month).
4. **Post** writes one balanced journal and raises invoices for city-ledger transfers. The ledger then
   compares its guest-ledger, advance-deposit and event balances with the HMS figures and flags any difference.
5. A correction is sent as version 2: posting it reverses version 1 first. Nothing is edited in place.

## Rules built in (Finance answers, Nov 2026)

| Rule | Where |
| --- | --- |
| Financial year ends 31 December; closing December moves the profit to retained earnings | Month-end |
| Prices include VAT 7.5%, on everything including golf and gym memberships | Settings, HMS mappings |
| Service charge and consumption tax are inclusive: set their rates when confirmed (now 0%) | Settings |
| Several Naira bank accounts; card terminals settle next day less charges | Settings > Bank accounts, Bank > Card settlement |
| Supplier payments: General Manager approves; N10,000,000 or more also needs the Director or Financial Controller | Payments |
| Golf and gym memberships go to deferred income (monthly release: manual journal until Phase 2) | HMS mappings |
| Payroll runs elsewhere: import its monthly journal from Excel | Journals > Import |
| Opening balances come from the current Excel sheet | Journals > Import > Opening balances |
| Statutory reports for IFRS; departmental P&L in the USALI layout | Reports |

Controls: journals must balance; posted entries are never edited or deleted (reverse instead); the
person who enters a journal or bill cannot approve it; closed months accept nothing; control accounts
(debtors, creditors, guest ledger, deposits) only move through their sub-ledger; five wrong passwords
lock an account for 15 minutes; every action is in the audit trail.

## Run for real

    cd ledger
    export LEDGER_DATABASE_URL=postgresql+psycopg://ledger:...@localhost/ledger   # SQLite works for a trial
    export LEDGER_SECRET_KEY=<long random string>
    export LEDGER_HMS_API_KEY=<random key>  LEDGER_HMS_SECRET=<random secret>
    python -m staysuite_ledger.seed --admin-user fc --admin-password '<10+ characters>'
    uvicorn staysuite_ledger.main:create_app --factory --host 0.0.0.0 --port 8100

On the HMS server set the same values: `PMS_LEDGER_URL=http://<ledger-server>:8100`,
`PMS_LEDGER_API_KEY`, `PMS_LEDGER_SECRET`. Serve both behind HTTPS on the staff network only.
Back up the ledger database every night, keep a weekly copy off site, and test a restore monthly.

## First steps for Finance

1. Sign in as the controller, add users (**Users**), and bank accounts (**Settings**).
2. Check the chart of accounts and the HMS mappings against your current chart.
3. Import opening balances from the Excel sheet, dated the day before go-live; another person approves.
4. Run one full month in parallel with the current method before switching over.

## Tests

    cd ledger && python -m pytest -q
