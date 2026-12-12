import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import {
  AppBridge,
  PostMessageTransport,
} from "@modelcontextprotocol/ext-apps/app-bridge";

const root = "/groundhog/tradingview";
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
  const tool = tools.tools.find((t) => t.name === "show_chart");
  const resource = await client.readResource({
    uri: tool._meta.ui.resourceUri,
  });
  const frame = document.createElement("iframe");
  frame.title = "Groundhog market chart";
  frame.sandbox = "allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox";
  document.body.append(frame);
  const ticker =
    decodeURIComponent(location.pathname.slice((root + "/chart/").length)) ||
    "MNDY";
  const query = { ticker, timeframe: "daily", period: "1y" };
  const bridge = new AppBridge(
    null,
    { name: "groundhog", version: "1" },
    { serverTools: {} },
  );
  let lastRequest = 0;
  bridge.oncalltool = async (params) => {
    if (!["show_chart", "list_chart_symbols", "edit_chart_watchlist", "list_chart_alerts", "create_price_alert"].includes(params.name))
      throw Error("Unknown chart tool");
    const sequence = params.name === "show_chart" ? ++lastRequest : 0;
    const result = await client.callTool(params);
    if (sequence && sequence === lastRequest && !result.isError)
      history.replaceState(
        null,
        "",
        root + "/chart/" + encodeURIComponent(result.structuredContent.ticker),
      );
    return result;
  };
  bridge.oninitialized = async () => {
    try {
      await bridge.sendToolInput({ arguments: query });
      await bridge.sendToolResult(
        await client.callTool({ name: "show_chart", arguments: query }),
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
