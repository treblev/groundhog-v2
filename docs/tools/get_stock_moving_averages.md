# `get_stock_moving_averages`

Calculate simple moving averages for one ticker using the last stored close of each completed Friday-ending week. Returns the latest completed week represented in the data, the average and number of closes used for each period, and an explicit insufficient-history status.

## Arguments

### `ticker`

Required stored ticker symbol, such as BTC-USD. Case-insensitive.

### `timeframe`

Required. Use weekly.

### `periods`

Required list of distinct positive periods in weeks, such as 50 and 200.

### `as_of`

Optional reference date in YYYY-MM-DD. Defaults to today in America/Phoenix.
