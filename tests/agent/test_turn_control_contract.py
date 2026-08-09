"""Opaque lifecycle-controller transport contracts.

The host carries controller envelopes and completion status through existing
lifecycle hooks.  It intentionally does not interpret controller policy.
"""

from types import SimpleNamespace

from agent.turn_finalizer import finalize_turn
from agent.turn_context import TurnContext
from tests.agent.test_api_content_sidecar import (
    _text_resp,
    wire_env as redirect_wire_env,
)


class _Agent:
    def __init__(self) -> None:
        self.api_mode = "chat_completions"
        self.max_iterations = 8
        self.iteration_budget = SimpleNamespace(remaining=7, used=1, max_total=8)
        self.quiet_mode = True
        self.model = "test-model"
        self.provider = "test-provider"
        self.base_url = ""
        self.session_id = "controller-session"
        self.context_compressor = SimpleNamespace(last_prompt_tokens=0)
        self.session_input_tokens = 0
        self.session_output_tokens = 0
        self.session_cache_read_tokens = 0
        self.session_cache_write_tokens = 0
        self.session_reasoning_tokens = 0
        self.session_prompt_tokens = 0
        self.session_completion_tokens = 0
        self.session_total_tokens = 0
        self.session_estimated_cost_usd = 0
        self.session_cost_status = "unknown"
        self.session_cost_source = "test"
        self._tool_guardrail_halt_decision = None
        self._interrupt_message = None
        self._response_was_previewed = False
        self._skill_nudge_interval = 0
        self._iters_since_skill = 0
        self.valid_tool_names = []
        self._budget_grace_call = False

    def _handle_max_iterations(self, *_args):
        raise AssertionError("not expected")

    def _emit_status(self, *_args, **_kwargs):
        pass

    def _safe_print(self, *_args, **_kwargs):
        pass

    def _save_trajectory(self, *_args, **_kwargs):
        pass

    def _cleanup_task_resources(self, *_args, **_kwargs):
        pass

    def _drop_trailing_empty_response_scaffolding(self, *_args, **_kwargs):
        pass

    def _persist_session(self, *_args, **_kwargs):
        pass

    def _file_mutation_verifier_enabled(self):
        return False

    def _turn_completion_explainer_enabled(self):
        return False

    def _drain_pending_steer(self):
        return None

    def clear_interrupt(self):
        pass

    def _sync_external_memory_for_turn(self, **_kwargs):
        pass


def test_opaque_controller_envelope_reaches_finalizer_status(monkeypatch):
    envelope = {"controller": "external", "request": {"opaque": True}}
    calls: list[tuple[str, dict]] = []

    def hook(name, **kwargs):
        calls.append((name, kwargs))
        if name == "transform_llm_output":
            return [
                {
                    "turn_control_status": "observed",
                    "completed": False,
                }
            ]
        return []

    monkeypatch.setattr("hermes_cli.lifecycle.invoke_hook", hook)

    result = finalize_turn(
        _Agent(),
        final_response="host response",
        api_call_count=1,
        interrupted=False,
        failed=False,
        messages=[
            {"role": "user", "content": "request"},
            {"role": "assistant", "content": "host response"},
        ],
        conversation_history=[],
        effective_task_id="task-1",
        turn_id="turn-1",
        user_message="request",
        original_user_message="request",
        _should_review_memory=False,
        _turn_exit_reason="text_response(final)",
        turn_control=envelope,
    )

    assert result["final_response"] == "host response"
    assert result["completed"] is False
    assert result["turn_control_finalization"] == {
        "status": "observed",
        "completed": False,
    }
    transform = next(kwargs for name, kwargs in calls if name == "transform_llm_output")
    assert transform["authoritative_turn_control"] == envelope
    post = next(kwargs for name, kwargs in calls if name == "post_llm_call")
    assert post["authoritative_turn_control"] == envelope


def test_mapping_transform_without_controller_preserves_normal_completion(monkeypatch):
    """Nonstandard mappings cannot acquire controller semantics by accident."""

    def hook(name, **_kwargs):
        if name == "transform_llm_output":
            return [{"turn_control_status": "blocked", "completed": False}]
        return []

    monkeypatch.setattr("hermes_cli.lifecycle.invoke_hook", hook)

    result = finalize_turn(
        _Agent(),
        final_response="host response",
        api_call_count=1,
        interrupted=False,
        failed=False,
        messages=[
            {"role": "user", "content": "request"},
            {"role": "assistant", "content": "host response"},
        ],
        conversation_history=[],
        effective_task_id="task-1",
        turn_id="turn-1",
        user_message="request",
        original_user_message="request",
        _should_review_memory=False,
        _turn_exit_reason="text_response(final)",
    )

    assert result["completed"] is True
    assert result["turn_control_finalization"] == {
        "status": "not_applicable",
        "completed": True,
    }


def _capture_loop_finalizer(monkeypatch, turn_control):
    """Run the real loop through its finalizer seam without a provider call."""
    from agent import conversation_loop

    context = TurnContext(
        user_message="request",
        original_user_message="request",
        messages=[{"role": "user", "content": "request"}],
        conversation_history=[],
        active_system_prompt=None,
        effective_task_id="task-1",
        turn_id="turn-1",
        current_turn_user_idx=0,
        turn_control=turn_control,
    )
    captured = {}

    monkeypatch.setattr(conversation_loop, "build_turn_context", lambda *_args, **_kwargs: context)

    def finalizer(_agent, **kwargs):
        captured.update(kwargs)
        return {"final_response": None, "completed": True}

    monkeypatch.setattr("agent.turn_finalizer.finalize_turn", finalizer)
    agent = SimpleNamespace(
        api_mode="chat_completions",
        max_iterations=0,
        iteration_budget=SimpleNamespace(remaining=0),
        _budget_grace_call=False,
    )
    result = conversation_loop.run_conversation(agent, "request")

    assert result == {"final_response": None, "completed": True}
    return captured


def test_conversation_loop_forwards_exact_opaque_turn_control_to_finalizer(monkeypatch):
    envelope = {"controller": "external", "request": {"opaque": True}}

    captured = _capture_loop_finalizer(monkeypatch, envelope)

    assert captured["turn_control"] is envelope


def test_conversation_loop_forwards_absent_turn_control_as_none(monkeypatch):
    captured = _capture_loop_finalizer(monkeypatch, None)

    assert captured["turn_control"] is None


def test_turn_context_envelope_reaches_real_conversation_finalizer(monkeypatch):
    """The Task 7 carrier affects the real loop result, not only a seam mock."""
    from agent import conversation_loop

    envelope = {"action": "redirect", "bounded_correction": {"remaining": 1}}
    context = TurnContext(
        user_message="request", original_user_message="request",
        messages=[{"role": "user", "content": "request"}], conversation_history=[],
        active_system_prompt=None, effective_task_id="task-1", turn_id="turn-1",
        current_turn_user_idx=0, turn_control=envelope,
    )
    agent = _Agent()
    agent.api_mode = "chat_completions"
    agent.max_iterations = 0
    agent.iteration_budget = SimpleNamespace(remaining=0, used=0, max_total=0)
    agent._budget_grace_call = False
    monkeypatch.setattr(agent, "_handle_max_iterations", lambda *_args: "host response")
    monkeypatch.setattr(conversation_loop, "build_turn_context", lambda *_args, **_kwargs: context)
    monkeypatch.setattr("hermes_cli.lifecycle.invoke_hook", lambda *_args, **_kwargs: [])

    result = conversation_loop.run_conversation(agent, "request")

    assert result["completed"] is False
    assert result["turn_control_finalization"] == {
        "status": "redirect", "completed": False, "action": "redirect",
        "correction_remaining": 0, "correction_consumed": True,
    }

def test_external_action_contract_preserves_only_generic_control_fields() -> None:
    from agent.turn_control import resolve_external_action

    action = resolve_external_action(
        {
            "action": "redirect",
            "goal": "deliver selected artifact",
            "evidence": {"selection": "current"},
            "route": {"owner": "external-engine"},
            "review": {"required": True},
            "bounded_correction": {"remaining": 1},
            "private_engine_state": "must-not-cross-boundary",
        }
    )

    assert action == {
        "action": "redirect",
        "goal": "deliver selected artifact",
        "evidence": {"selection": "current"},
        "route": {"owner": "external-engine"},
        "review": {"required": True},
        "bounded_correction": {"remaining": 1},
    }


def test_external_action_contract_fails_closed_for_unknown_action() -> None:
    from agent.turn_control import resolve_external_action

    assert resolve_external_action({"action": "execute"}) is None


def test_run_conversation_executes_bounded_redirects_through_production_loop(
    redirect_wire_env, monkeypatch,
) -> None:
    """Removing the production redirect branch must break this contract."""
    from agent import turn_control
    from agent import turn_finalizer

    make_agent, handler, _db, _session_id = redirect_wire_env
    agent = make_agent()
    agent.max_iterations = 2
    monkeypatch.setattr(
        agent,
        "_handle_max_iterations",
        lambda *_args: "bounded correction exhausted",
    )
    envelope = {
        "action": "redirect", "goal": "repair selected output",
        "bounded_correction": {"remaining": 2},
    }
    handler.response_queue.extend([
        _text_resp("first terminal response"),
        _text_resp("second terminal response"),
    ])

    lifecycle_calls: list[str] = []

    def lifecycle(hook_name, **_kwargs):
        lifecycle_calls.append(hook_name)
        if hook_name == "pre_llm_call":
            return [{"turn_control": envelope}]
        return []

    monkeypatch.setattr("hermes_cli.lifecycle.invoke_hook", lifecycle)

    transitions: list[tuple[int, int, str]] = []
    real_schedule = turn_control.schedule_external_correction

    def tracked_schedule(current):
        before = current["bounded_correction"]["remaining"]
        outcome = real_schedule(current)
        assert outcome is not None
        transitions.append(
            (before, current["bounded_correction"]["remaining"], outcome["status"])
        )
        return outcome

    monkeypatch.setattr(turn_control, "schedule_external_correction", tracked_schedule)

    finalization = {"calls": 0, "persist_calls": 0, "active": False}
    real_finalize = turn_finalizer.finalize_turn
    real_persist = agent._persist_session

    def tracked_persist(messages, conversation_history=None):
        if finalization["active"]:
            finalization["persist_calls"] += 1
        return real_persist(messages, conversation_history)

    def tracked_finalize(*args, **kwargs):
        finalization["calls"] += 1
        finalization["active"] = True
        try:
            return real_finalize(*args, **kwargs)
        finally:
            finalization["active"] = False

    monkeypatch.setattr(agent, "_persist_session", tracked_persist)
    monkeypatch.setattr(turn_finalizer, "finalize_turn", tracked_finalize)

    result = agent.run_conversation(
        "original request", conversation_history=[], task_id="redirect-task"
    )

    assert transitions == [(2, 1, "redirect"), (1, 0, "redirect")]
    assert envelope["bounded_correction"]["remaining"] == 0
    llm_requests = [request for request in handler.captured_requests if "messages" in request]
    assert len(llm_requests) == 2
    second_input = llm_requests[1]["messages"]
    assert second_input[-1]["role"] == "user"
    assert second_input[-1]["content"] == "repair selected output"
    roles = [message["role"] for message in result["messages"]]
    assert all(left != right for left, right in zip(roles, roles[1:]))
    assert finalization == {"calls": 1, "persist_calls": 1, "active": False}
    assert result["turn_control_finalization"] == {
        "status": "budget_exhausted",
        "completed": False,
        "action": "redirect",
        "correction_remaining": 0,
        "correction_consumed": False,
    }
    assert lifecycle_calls.count("post_llm_call") == 1


def test_finalizer_consumes_redirect_budget_and_reports_action_metadata(monkeypatch):
    monkeypatch.setattr("hermes_cli.lifecycle.invoke_hook", lambda *_args, **_kwargs: [])
    result = finalize_turn(
        _Agent(), final_response="host response", api_call_count=1, interrupted=False,
        failed=False, messages=[{"role": "user", "content": "request"}, {"role": "assistant", "content": "host response"}],
        conversation_history=[], effective_task_id="task-1", turn_id="turn-1",
        user_message="request", original_user_message="request", _should_review_memory=False,
        _turn_exit_reason="text_response(final)",
        turn_control={"action": "redirect", "bounded_correction": {"remaining": 1}},
    )

    assert result["completed"] is False
    assert result["turn_control_finalization"] == {
        "status": "redirect",
        "completed": False,
        "action": "redirect",
        "correction_remaining": 0,
        "correction_consumed": True,
    }


def test_finalizer_applies_redirect_envelope_and_exhausted_correction_budget(monkeypatch):
    monkeypatch.setattr("hermes_cli.lifecycle.invoke_hook", lambda *_args, **_kwargs: [])
    result = finalize_turn(
        _Agent(), final_response="host response", api_call_count=1, interrupted=False,
        failed=False, messages=[{"role": "user", "content": "request"}, {"role": "assistant", "content": "host response"}],
        conversation_history=[], effective_task_id="task-1", turn_id="turn-1",
        user_message="request", original_user_message="request", _should_review_memory=False,
        _turn_exit_reason="text_response(final)",
        turn_control={"action": "redirect", "bounded_correction": {"remaining": 0}},
    )
    assert result["completed"] is False
    assert result["turn_control_finalization"] == {
        "status": "budget_exhausted",
        "completed": False,
        "action": "redirect",
        "correction_remaining": 0,
        "correction_consumed": False,
    }


def test_finalizer_applies_approve_stop_and_unavailable_actions(monkeypatch):
    monkeypatch.setattr("hermes_cli.lifecycle.invoke_hook", lambda *_args, **_kwargs: [])
    expected = {
        "approve": (True, "approve"),
        "stop": (True, "stop"),
        "unavailable": (False, "unavailable"),
    }
    for action, (completed, status) in expected.items():
        result = finalize_turn(
            _Agent(), final_response="host response", api_call_count=1, interrupted=False,
            failed=False, messages=[{"role": "user", "content": "request"}, {"role": "assistant", "content": "host response"}],
            conversation_history=[], effective_task_id="task-1", turn_id="turn-1",
            user_message="request", original_user_message="request", _should_review_memory=False,
            _turn_exit_reason="text_response(final)", turn_control={"action": action},
        )
        assert result["completed"] is completed
        assert result["turn_control_finalization"]["status"] == status
        assert result["turn_control_finalization"]["action"] == action
