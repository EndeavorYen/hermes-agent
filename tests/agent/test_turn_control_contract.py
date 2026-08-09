"""Opaque lifecycle-controller transport contracts.

The host carries controller envelopes and completion status through existing
lifecycle hooks.  It intentionally does not interpret controller policy.
"""

from types import SimpleNamespace

from agent.turn_finalizer import finalize_turn


class _Agent:
    def __init__(self) -> None:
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
