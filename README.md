# tradebot

An ETF trading bot with machine learning that keeps Australian tax records.

## The journey: how I tried to beat the S&P 500 (and lost)

I set out to build an AI trading bot that would beat the market. Here's how that went.

1. **The dream.** I built an ETF bot with 6 strategies and a machine-learning model, hooked it up to a broker, made it keep full Australian tax records and put it on a daily schedule. I felt unstoppable.
2. **First reality check.** The backtest came back: the model was right about 51% of the time, a coin flip with extra steps. Over 2009–2019, buying the S&P 500 and doing nothing made about **14% a year**. My bot made about **4.5%**.
3. **Bargaining.** Fine, more models. I tested about 70 variants (linear models, random forests, gradient boosting, ensembles, market-regime detection) plus 50 rounds of automated tuning. The best got about **6% a year**, still less than half the S&P 500.
4. **Going all in.** If monthly trading is too slow, day trade it. I built a minute-by-minute bot, tried five strategies on ten years of 1-minute data, and tested it properly: settings picked on 2016–2021, pass/fail rules written down first, then one shot at 2022–2026. The best strategy made **+1.1% a year**, the one I'd actually have run made **−0.8%**, and the S&P 500 made **+9.8%**. (That code isn't in this repo.)
5. **Acceptance.** I joined the long list of people who tried to beat the S&P 500 and got humbled. The bot works exactly as designed; the market is just better at this than me.

**What I took away:** trading costs eat small edges alive, most of the market's gains come while you're holding it rather than while you're cleverly in and out, and an honest backtest is worth more than a bot that claims 50% returns. Index funds remain undefeated. Everything below still works. It just doesn't make money.

## What's in it

- **6 classic strategies:** trend following, momentum, mean reversion, breakout, MACD and Bollinger bands, plus an ensemble that averages them.
- **A machine-learning model:** gradient-boosted trees that predict which ETFs will beat the others over the next month. It uses about 40 features, including the strategy signals.
- **An honest walk-forward backtest:** the model is never tested on data it trained on, trading costs are included, and every strategy is compared with simply buying SPY and holding it.
- **Alpaca paper trading by default.** Live trading needs an explicit opt-in.
- **Safety limits:** a cap on capital, a daily loss limit, a halt after a 20% drawdown, and a kill switch.
- **ATO-ready records:** every fill, dividend, withholding tax amount, fee and cash movement goes into a ledger in AUD at RBA exchange rates. FIFO CGT, the 12-month discount and loss carry-forward are calculated, and an **Excel workbook** is regenerated after every run.

> **Read this first.** In the backtest from 2009 to 2026, **no strategy beat simply buying SPY and holding it**, including the ML model (see `reports/backtest_summary.csv`). The model's out-of-sample accuracy is about 51%, barely better than a coin flip. That's the normal result for public price data, and this project shows it honestly instead of hiding it. Some strategies (momentum, trend) had **smaller drawdowns** than SPY, but they also had lower returns. Treat this as a learning project, not a way to make money. A later study tested about 70 model, allocation and regime variants plus 50 tuned settings on 2009–2019 data with a realistic holdings simulator. The best reached about 6% a year, while SPY returned about 14%.
>
> This is not financial or tax advice. Get a registered tax agent (check the Tax Practitioners Board register) to review the Excel records before you lodge.

## Setup

```bash
cd ~/trading
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env     # then add your Alpaca PAPER keys
.venv/bin/python -m pytest
```

1. Create an account at <https://alpaca.markets> and open the **Paper Trading** account. Paper accounts are free and use fake money.
2. Generate paper API keys and put them in `.env` as `ALPACA_PAPER_API_KEY` and `ALPACA_PAPER_API_SECRET`.
3. Check that Alpaca accepts Australian residents for a **live** account before relying on it. If it doesn't, Interactive Brokers is the usual alternative, and the broker code is isolated in `tradebot/broker.py`.

## Commands

```bash
.venv/bin/python -m tradebot backtest          # every strategy vs buy & hold, saves reports/backtest.png
.venv/bin/python -m tradebot run --dry-run     # show what it would trade
.venv/bin/python -m tradebot run               # sync records, check limits, trade (run once a day)
.venv/bin/python -m tradebot status            # account, positions, targets
.venv/bin/python -m tradebot report --fy 2026-27   # Excel tax workbook for one financial year
.venv/bin/python -m tradebot stop / resume     # kill switch
.venv/bin/python -m tradebot add-cash deposit 150 --usd 97.50 --note "CommBank -> Alpaca"
.venv/bin/python -m tradebot add-expense "VPS hosting" 7.50 --category server --receipt "Gmail 3 Dec"
```

`run` is safe to call every day. It picks new targets **monthly**, and on the other days it only finishes any trades still outstanding. Orders sent while the US market is closed queue for the next open (about 1:30am AEDT).

## Runs automatically every day

macOS runs `scripts/daily.sh` at **8:30am** (after the US market closes) via
`~/Library/LaunchAgents/com.tradebot.daily.plist`. If the Mac is asleep it runs on wake.
Orders it places queue and fill at the next US open (~1:30am Sydney); the Mac doesn't need to be awake then.
In paper mode it also commits + pushes `records/paper/` to GitHub. Log: `logs/run.log`.

```bash
launchctl bootout gui/$(id -u)/com.tradebot.daily     # turn the schedule off
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.tradebot.daily.plist   # back on
```

## No-debt safety (hard-coded)

- Long-only: the bot only buys with cash it already has and only sells shares it owns. No margin, no shorting, no options, so **the most you can lose is what you put in**.
- `HARD_MAX_CAPITAL_USD = 1000` in `tradebot/config.py`: `.env` can't raise the bot above this.
- Every order plan is checked: refuses to sell more than owned or to hold more than the capital limit.
- Won't trade if cash is negative, any short position exists, or earlier orders are still waiting to fill (no double-buying).
- **Live mode refuses to trade** unless margin and shorting are switched off on the account: `python -m tradebot secure-account`.
- Plus: daily loss limit (5%), 20% drawdown halt, kill switch (`python -m tradebot stop`).

## Going live (only after 1–3 months of paper trading)

1. Put your live keys in `.env` as `ALPACA_LIVE_API_KEY` and `ALPACA_LIVE_API_SECRET`.
2. Set `TRADING_MODE=live` and `LIVE_TRADING_CONFIRM=I-ACCEPT-REAL-MONEY-RISK`.
3. Keep `MAX_CAPITAL_USD=100`. The bot never uses more than this, whatever the account balance.
4. Record every bank → broker transfer in AUD with `add-cash`. Alpaca's own deposits sync automatically in USD.

## Paper trading log on GitHub

In paper mode, every `run` also writes `records/paper/` (trades.csv, decisions.csv, dividends_fees.csv). Commit and push it to keep a visible history on GitHub. **Live (real money) records are never written there:** they stay in `data/` and `reports/`, which are kept out of git.

## Tax records (Australia)

Everything is stored in `data/ledger.db`, and `reports/tax_records_<mode>.xlsx` is rebuilt after every run. The workbook has these sheets:

| Sheet | What it's for |
|---|---|
| Summary | Per financial year: net capital gain (**Item 18**), losses carried forward, foreign dividends and tax withheld (**Item 20**) |
| CGT Events | Each sale matched to the purchase it came from (FIFO): cost base, proceeds, gain, days held, discount eligibility |
| Trades | Every fill: UTC time, Australian trade date, USD price, the RBA rate used, AUD value |
| Dividends & Withholding | Dividends, US withholding tax and fees, in USD and AUD |
| Cash In-Out | Deposits and withdrawals |
| Holdings (cost base) | Parcels you still hold, with their AUD cost base |
| Expenses | Expenses you entered yourself. Keep the receipts |
| Decisions | Why the bot traded each time (signals, model version, git commit). Useful evidence if the ATO asks about wash sales |
| Notes | The methods used and how they map to the tax return |

**Your checklist:**
- Fill in the broker's **W-8BEN** form. Under the treaty it cuts US dividend withholding to 15%.
- **Back up `data/` (encrypted).** It's deliberately kept out of GitHub. Keep the records for at least **5 years** after lodging.
- Save the broker's annual statements alongside the workbook.
- Use `add-expense` for anything you spend on this, and ask your tax agent whether it's deductible.
- The tax year runs 1 July – 30 June. Lodge by 31 October, or later through a tax agent.

## Project layout

```
tradebot/
  config.py        settings, ETF universe, limits
  data.py          Yahoo Finance prices (cached)
  features.py      ~40 technical / cross-sectional / market-regime features + labels
  strategies.py    6 rule strategies + ensemble
  model.py         gradient boosting, walk-forward training
  portfolio.py     scores -> capped long-only weights
  backtest.py      cost-aware walk-forward backtest vs baselines
  broker.py        Alpaca REST (paper/live), live-mode guard
  risk.py          kill switch, daily loss, drawdown halt
  fx.py            RBA AUD/USD rates
  ledger.py        SQLite record of everything
  tax.py           FIFO CGT, 12-month discount, loss ordering, FY summary
  excel_report.py  the Excel workbook
  live.py          daily runner
tests/             unit tests (tax maths, ledger, Excel, backtest, no look-ahead)
```
