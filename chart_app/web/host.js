import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import {
  AppBridge,
  PostMessageTransport,
} from "@modelcontextprotocol/ext-apps/app-bridge";

const root = "/groundhog/tradingview";
const cleanOperations = location.pathname.replace(/\/$/, "") === "/groundhog/operations";
const operations = location.pathname === root + "/operations" || cleanOperations;
if (operations) document.title = "Groundhog Operations";
const entry = operations ? "show_operations" : "show_chart";
async function openChart() {
  const client = new Client(
    { name: "groundhog-chart-host", version: "1" },
    {
      capabilities: {
        extensions: {
          "io.modelcontextprotocol/ui": {
            mimeTypes: ["text/html;profile=mcp-app"],
          },
        },
      },
    },
  );
  await client.connect(
    new StreamableHTTPClientTransport(new URL(root + "/mcp", location.href)),
  );
  const tools = await client.listTools();
  const tool = tools.tools.find((t) => t.name === entry);
  const resource = await client.readResource({
    uri: tool._meta.ui.resourceUri,
  });
  const frame = document.createElement("iframe");
  frame.title = operations ? "Groundhog Operations" : "Groundhog market chart";
  frame.sandbox = "allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox";
  // The sandboxed chart cannot read the host URL directly.
  const filterKeys = ["ticker", "from_date", "to_date", "alert_types"];
  const initial = new URLSearchParams();
  const params = new URLSearchParams(location.search);
  for (const key of filterKeys)
    for (const value of params.getAll(key)) initial.append(key, value);
  frame.name = initial.toString();
  document.body.append(frame);
  const ticker =
    decodeURIComponent(location.pathname.slice((root + "/chart/").length)) ||
    "MNDY";
  const query = operations ? {} : { ticker, timeframe: "daily", period: "1y" };
  const bridge = new AppBridge(
    null,
    { name: "groundhog", version: "1" },
    { serverTools: {} },
  );
  let lastRequest = 0;
  bridge.oncalltool = async (params) => {
    if (operations) {
      if (params.name !== entry) throw Error("Read-only Operations view");
      return client.callTool({name:entry, arguments:{}});
    }
    if (!["show_chart", "list_chart_symbols", "edit_chart_watchlist", "list_chart_alerts", "create_price_alert", "manage_price_rules"].includes(params.name))
      throw Error("Unknown chart tool");
    if (params.name === "list_chart_alerts" && !params.arguments?.before) {
      const url = new URL(location.href);
      for (const key of filterKeys) {
        url.searchParams.delete(key);
        const value = params.arguments?.[key];
        if (value) {
          for (const item of [value].flat()) url.searchParams.append(key, item);
        }
      }
      history.replaceState(null, "", url);
    }
    const sequence = params.name === "show_chart" ? ++lastRequest : 0;
    const result = await client.callTool(params);
    if (sequence && sequence === lastRequest && !result.isError)
      history.replaceState(
        null,
        "",
        root + "/chart/" + encodeURIComponent(result.structuredContent.ticker) + location.search + location.hash,
      );
    return result;
  };
  bridge.oninitialized = async () => {
    try {
      await bridge.sendToolInput({ arguments: query });
      await bridge.sendToolResult(
        await client.callTool({ name: entry, arguments: query }),
      );
      document.querySelector("#status").hidden = true;
    } catch (err) {
      showError(err);
    }
  };
  await bridge.connect(
    new PostMessageTransport(frame.contentWindow, frame.contentWindow),
  );
  frame.srcdoc = resource.contents[0].text;
}
function showError(err) {
  document.querySelector("#status").textContent =
    "Unable to open chart. " + err.message;
}
openChart().catch(showError);
