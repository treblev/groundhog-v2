# Groundhog TradingView

Open `/groundhog/tradingview/chart` for the personal watchlist or append a ticker for a deep link. MNDY opens by default. The right sidebar starts with MNDY, ANT, WMT, and COST. Use Add symbol or the remove button beside a ticker to edit the list. Chrome and OpenClaw share the saved list. These edits affect only the chart view. The picker also accepts manually entered symbols with stored prices.

Use **Stock alerts** to review weekday equity alerts across tickers. The feed reads the stored events used for Telegram, so alerts appear as soon as they are recorded. Use **Refresh alerts** to check for new alerts and **Load older alerts** to browse history.

For stocks in the configured watchlist, click a chart price and choose **Add alert**. Edit the price, choose a crossing direction and save. With no price selected, the form uses the latest daily close. Rules are stored in DuckDB. Crossing evaluation and delivery are tracked separately in #25 and #26.

## Build and run

From a clean checkout, create the Python environment with Python 3.12 or newer and build the chart with Node.js and npm. If `python3` points to an older interpreter, use the path to your newer interpreter in the first command.

```sh
python3 -m venv venv
venv/bin/python -m pip install -r requirements.txt
(cd chart_app/web && npm ci && npm run build)
```

Set `GROUNDHOG_DB_PATH` to an existing Groundhog database. For new and existing databases, run `venv/bin/python ingestion/schema.py` with that variable set to create the tables. Start the chart with `venv/bin/python -m chart_app.server`, then open `http://127.0.0.1:8080/groundhog/tradingview/chart`.

The default access policy allows loopback clients. The production user unit sets the trusted home subnet, accepted hostnames, and port. The chart uses the repo's MCP 2.3 Python dependency. Its compiled JavaScript and HTML are served locally.

## Production

Build the chart in the shared production checkout at `/home/openclaw/apps/groundhog` as `openclaw`. Preserve local changes to `config/watchlist.txt` and the chart sidebar database next to DuckDB. Run the following commands from the checkout root after building the assets.

```sh
install -m 0644 deploy/systemd/user/groundhog-chart.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable groundhog-chart.service
systemctl --user restart groundhog-chart.service
```

Merge the entry from `deploy/openclaw/chart-portal.json` into `/home/openclaw/.openclaw/portals.json`. Open the `groundhog-tradingview` portal to start the service and load `/groundhog/tradingview/chart` on port 8080. Closing the portal or restarting the Gateway retires the portal link. Reopening it reconnects to the running chart service. The chart also remains available directly at the machine's home LAN address.
