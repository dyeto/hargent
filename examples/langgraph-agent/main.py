"""A hand-written LangGraph graph, run by Hargent: it asks the user's team once per conversation,
then helps with tickets using the demo MCP tools (creating a ticket asks for approval).

export OPENROUTER_API_KEY=sk-or-...
uv run hargent demo-mcp                         # terminal 1 (demo tools on :9100)
uv run hargent serve --app main:app --port 8000  # terminal 2, from this folder
"""

import os

from langchain_core.messages import SystemMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.runtime import Runtime
from langgraph.types import interrupt

from hargent import Hargent, LangGraphAgent, McpServer, ModelProviderConfig
from hargent.agents import LangGraphDeps, RunContext
from hargent.tools import mcp_tools

MODEL = os.environ.get("OPENROUTER_MODEL", "openrouter/free")
DEMO_MCP = os.environ.get("DEMO_MCP_URL", "http://127.0.0.1:9100/mcp")


class State(MessagesState, total=False):
    team: str


def build(deps: LangGraphDeps) -> StateGraph:
    """Called once; Hargent compiles the graph with its checkpointer."""

    def ask_team(state: State) -> dict:
        # A question in the chat; the answer stays in the conversation's state.
        return {"team": interrupt("Which team are you on?")}

    async def model(state: State, runtime: Runtime[RunContext]) -> dict:
        chat = await deps.chat_model(runtime.context)  # the run's model: the default or the user's pick
        system = SystemMessage(f"You help the {state['team']} team with their tickets. Use the tools.")
        return {"messages": [await chat.bind_tools(deps.tools).ainvoke([system, *state["messages"]])]}

    graph = StateGraph(State, context_schema=RunContext)
    graph.add_node("ask_team", ask_team)
    graph.add_node("model", model)
    graph.add_node("tools", ToolNode(deps.tools))  # tools that need approval ask first
    graph.add_conditional_edges(START, lambda s: "model" if s.get("team") else "ask_team")
    graph.add_edge("ask_team", "model")
    graph.add_conditional_edges("model", tools_condition, ["tools", END])
    graph.add_edge("tools", "model")
    return graph


app = Hargent(
    mcp_servers=[McpServer(name="demo", url=DEMO_MCP)],
    model_providers=[
        ModelProviderConfig(
            name="openrouter",
            base_url="https://openrouter.ai/api/v1",
            api_key=os.environ["OPENROUTER_API_KEY"],
        ),
    ],
    agents=[
        LangGraphAgent(
            name="tickets",
            title="Tickets",
            description="A hand-written LangGraph graph with the demo tools.",
            model=f"openrouter:{MODEL}",
            starters=["Create a ticket titled VPN down", "List the open tickets"],
            graph=build,
            tools=[mcp_tools("demo")],
        )
    ],
).app
