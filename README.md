# Groundhog v2

[Groundhog v1](https://github.com/treblev/groundhog)

## Why Groundhog v2

We upgraded from MCP 1.27.1 to 2.3.0 to get tool-catalog caching, simpler client APIs, and modern support for requests that pause for human approval. We upgraded LangChain to 1.5.2 at the same time so we could build on the newer agent and Ollama integrations for `/ask` progress, tracing, and reasoning experiments. Catalog caching can save MCP requests. Choosing which tool definitions reach Ollama is what reduces model input.

We made v2 a separate repository so the original deployment could keep running during the migration. Before switching production to v2, we verified that `/ask` and existing MCP clients still worked and that calendar writes still required human approval.

## Fitness benchmarks

[Save a timed workout, view the repeat schedule and compare attempts](docs/Fitness_Benchmarks.md).
