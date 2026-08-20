from __future__ import annotations

from langgraph.graph import StateGraph

from services.agent.state import AnalysisState

# Nodes and edges land in later prompts (retrieve, analyze, propose charts,
# validate, retry). This just confirms the state schema and StateGraph are
# wired together correctly before anything gets built on top of it — not
# compiled yet, since a graph with no nodes/edges has nothing to run.
graph_builder = StateGraph(AnalysisState)
