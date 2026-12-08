# Groundhog TradingView

Open `/groundhog/tradingview/chart` for the personal watchlist or append a ticker for a deep link. MNDY opens by default. The right sidebar starts with MNDY, ANT, WMT, and COST. Use Add symbol or the remove button beside a ticker to edit the list. Chrome and OpenClaw share the saved list. These edits affect only the chart view. The picker also accepts manually entered symbols with stored prices.

## Build and run

From the repo root, with the Groundhog Python environment installed:

```sh
(cd chart_app/web && npm ci && npm run build)
GROUNDHOG_DB_PATH=/path/to/groundhog.duckdb venv/bin/python -m chart_app.server
```

The default access policy allows loopback clients. The production user unit sets the trusted home subnet, accepted hostnames, and port. The chart uses the repo's MCP 2.3 Python dependency. Its compiled JavaScript and HTML are served locally.

## Production

The production unit runs from `/home/openclaw/apps/groundhog`. Deploy the chart Python sources and the built `chart_app/web/dist` directory together. Install `deploy/systemd/user/groundhog-chart.service` under the `openclaw` user's systemd configuration, reload user units, and enable the chart unit. Restart the chart unit after changing the card or Python service.

Merge the entry from `deploy/openclaw/chart-portal.json` into `/home/openclaw/.openclaw/portals.json`. Open the `groundhog-tradingview` portal to start the service and load `/groundhog/tradingview/chart` on port 8080. Closing the portal or restarting the Gateway retires the portal link. Reopening it reconnects to the running chart service. The chart also remains available directly at the machine's home LAN address.
