# MCP server in Docker

The `hargent:dev` image, configured by `hargent.yaml` and `.env`, using an MCP server running on this
machine.

```bash
docker build -f deploy/Dockerfile -t hargent:dev .   # once, from the repository root

cd examples/mcp-docker
cp .env.example .env                                  # set OPENROUTER_API_KEY
# set the MCP server's url in hargent.yaml
docker compose up
```

Open http://localhost:8000 and enter the setup token printed in the logs. The server's tools appear as
`my-server__<tool>`; tools not annotated read-only ask for approval.

Data lives in the `hargent-data` volume; `docker compose down -v` removes it.
