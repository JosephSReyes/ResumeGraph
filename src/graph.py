"""Graph compilation & cyclic routing.

Wires the four existing node functions (specs 02-04) into a StateGraph with
the correction cycle: validation -> route_after_validation -> either back
to resume_tailor (an outstanding error under the loop bound) or END. This
module adds no new node behavior -- it only composes what already exists.
"""

import os

from dotenv import load_dotenv
from langgraph.graph import END, START, StateGraph

from src.nodes import (
    _parse_validation_errors,
    cover_letter_node,
    keyword_extractor_node,
    resume_tailor_node,
    validation_node,
)
from src.state import GenerationState

load_dotenv()

# The only place the loop bound is sourced from config (spec 05 S3);
# route_after_validation below only ever compares against this name.
MAX_CORRECTION_LOOPS = int(os.environ["MAX_CORRECTION_LOOPS"])


# --------------------------------------------------------------------------
# Transition logging (observability only -- the wrapped call is unchanged)
# --------------------------------------------------------------------------


def _keyword_extractor(state: GenerationState) -> dict:
    print(f"-> keyword_extractor_node (loop {state.loop_count})")
    return keyword_extractor_node(state)


def _resume_tailor(state: GenerationState) -> dict:
    print(f"-> resume_tailor_node (loop {state.loop_count})")
    return resume_tailor_node(state)


def _cover_letter(state: GenerationState) -> dict:
    print(f"-> cover_letter_node (loop {state.loop_count})")
    return cover_letter_node(state)


def _validation(state: GenerationState) -> dict:
    print(f"-> validation_node (loop {state.loop_count})")
    result = validation_node(state)
    errors = result["validation_errors"]
    if errors:
        by_section, rerun_all = _parse_validation_errors(errors)
        sections = "ALL" if rerun_all else ", ".join(sorted(by_section.keys()))
        print(f"   {len(errors)} outstanding error(s); sections to re-run: {sections}")
    else:
        print("   0 outstanding errors")
    return result


# --------------------------------------------------------------------------
# The system's only branch point (spec 05 S3)
# --------------------------------------------------------------------------


def route_after_validation(state: GenerationState) -> str:
    """Clean OR bound-reached goes to output; only outstanding errors under
    the bound cycle back. loop_count is compared, never modified, here --
    the validator (spec 04) is its only writer.

    Uses "> MAX_CORRECTION_LOOPS", not ">=" -- spec 05's own worked example
    ("total validation-node invocations is 4: initial + 3 corrections")
    requires it: with ">=" the run would stop after only 3 total validation
    calls / 2 corrections. The owner confirmed (2026-07-30) the "4 total
    calls" narrative is authoritative over the spec's literal ">=" snippet,
    which was itself inconsistent with its own stated arithmetic -- see
    spec 05 Live acceptance for the full trace. This means a fully-exhausted
    run's final loop_count is 4, not the spec's stated 3.
    """
    if not state.validation_errors:
        return "output"
    if state.loop_count > MAX_CORRECTION_LOOPS:
        return "output"
    return "correct"


# --------------------------------------------------------------------------
# Compilation
# --------------------------------------------------------------------------


def build_graph():
    g = StateGraph(GenerationState)
    g.add_node("keyword_extractor_node", _keyword_extractor)
    g.add_node("resume_tailor_node", _resume_tailor)
    g.add_node("cover_letter_node", _cover_letter)
    g.add_node("validation_node", _validation)

    g.add_edge(START, "keyword_extractor_node")
    g.add_edge("keyword_extractor_node", "resume_tailor_node")
    g.add_edge("resume_tailor_node", "cover_letter_node")
    g.add_edge("cover_letter_node", "validation_node")
    g.add_conditional_edges(
        "validation_node",
        route_after_validation,
        {"correct": "resume_tailor_node", "output": END},
    )
    return g.compile()


graph = build_graph()
