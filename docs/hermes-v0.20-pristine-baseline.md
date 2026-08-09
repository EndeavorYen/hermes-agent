# Pristine v0.20.0 macOS baseline

This is the comparison baseline for the unmodified `v2026.8.3` release
(`3c27eb6234bf91b8ceee9e9071591b31e9b148cb`, package version `0.20.0`).
It records only normalized, reproducible test evidence; raw logs and runtime
diagnostics remain local.

## Environment and command

- Platform: macOS 26.5.2 (25F84), Apple Silicon.
- Python: CPython 3.11.15; SQLite 3.53.1.
- uv: 0.11.6.
- Install command: `uv sync --extra dev --extra all --frozen`.
- Full-suite command: `scripts/run_tests.sh -j 8`.

The suite was executed from a detached exact-tag worktree with a disposable,
isolated test home. The selected local virtual environment was checked before
and after the run to confirm that it still imported pytest 9.1.1 and used the
same local CPython interpreter. No live Hermes configuration, runtime pointer,
or production checkout is part of this baseline.

An earlier run whose local test environment was replaced during execution and
then fell back to a sibling interpreter is invalid and explicitly excluded
from this baseline.

## Evidence binding

Evidence bundle identifier: `pristine-v2026.8.3-macos26.5.2-valid-r1`.
The following SHA-256 values identify the private, provenance-valid evidence
without publishing paths or raw output:

- Parsed valid-run result JSON:
  `61ed0dc1a6bd66ea86c730fff350e2d2e74e868b4d84177f7436960d82ca9ca0`
- Independent rerun outcome table:
  `505583c54ed13282e969eb4246bca9f3e99062fd263816c48f1698fbfb24bf86`
- Canonical valid-run summary log:
  `68b7e7ee5b99e38a486db9428543139be4ad7b901aa05f3a3ccf855b5234290a`

## Totals

The provenance-valid full run exited 1 after 653 seconds: 2,599 test files,
25,189 passed tests, and 68 failed tests. The runner also reported two files
which failed once and passed on its retry. All 70 reported failure node IDs
were independently rerun. The 68 rows below reproduced; the two
non-reproducible node IDs were
`tests/hermes_cli/test_config_read_guard.py::test_no_raw_config_yaml_reads_outside_owner_modules`
and
`tests/tools/test_zombie_process_cleanup.py::TestDelegationCleanup::test_timed_out_child_keeps_relay_session_until_its_turn_exits`.
They are flakes, not admitted baseline exceptions.

| Reproducible test | Normalized assertion fingerprint | Classification |
| --- | --- | --- |
| `tests/agent/test_auxiliary_transport_autodetect.py::test_resolve_provider_client_kimi_coding_wraps_anthropic` | Kimi Coding resolves OpenAI instead of Anthropic Messages client | provider-wire contract |
| `tests/agent/test_auxiliary_named_custom_providers.py::TestProvidersDictApiModeAnthropicMessages::test_resolve_provider_client_returns_anthropic_client` | expected Anthropic client, got OpenAI | provider-wire contract |
| `tests/agent/test_nous_portal_anthropic_wire.py::TestClientShape::test_portal_jwt_authenticates_with_bearer_not_x_api_key` | Anthropic SDK import unavailable | optional provider dependency |
| `tests/agent/test_nous_portal_anthropic_wire.py::TestClientShape::test_portal_bearer_does_not_also_send_env_anthropic_api_key` | Anthropic SDK import unavailable | optional provider dependency |
| `tests/agent/test_set_runtime_main_custom_provider.py::TestResolveAutoCustomEndToEnd::test_named_custom_anthropic_messages_keeps_full_name_and_url` | named custom provider collapses to OpenAI wire | provider-wire contract |
| `tests/agent/test_vision_routing_31179.py::TestTextOnlyMainSkippedForVision::test_vision_capable_main_used` | expected vision-capable main runtime, got none | provider-routing contract |
| `tests/gateway/test_shutdown_forensics.py::TestSpawnAsyncDiagnostic::test_spawns_subprocess_and_writes_output` | diagnostic subprocess/output object is none | gateway subprocess contract |
| `tests/gateway/test_systemd_notify.py::test_notify_supports_systemd_abstract_socket` | abstract systemd socket path missing | Linux-only socket behavior on macOS |
| `tests/hermes_cli/test_service_manager.py::test_seed_supervise_skeleton_creates_expected_layout` | event directory mode is 01730, expected 03730 | macOS filesystem-mode behavior |
| `tests/plugins/memory/test_hindsight_provider.py::TestConfig::test_get_client_passes_idle_timeout_to_hindsight_embedded` | hindsight feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/plugins/memory/test_hindsight_provider.py::TestPrefetchServerRetainVisibility::test_prefetch_waits_for_server_completion_before_recall` | recall list is empty | hindsight prefetch contract |
| `tests/plugins/memory/test_hindsight_provider.py::TestPrefetchServerRetainVisibility::test_prefetch_proceeds_after_server_wait_timeout` | no recall after timeout | hindsight prefetch contract |
| `tests/plugins/memory/test_hindsight_provider.py::TestPrefetchServerRetainVisibility::test_timed_out_ops_are_dropped_not_repolled` | timed-out operations remain retained | hindsight prefetch contract |
| `tests/plugins/memory/test_hindsight_provider.py::TestPrefetchServerRetainVisibility::test_operation_notfound_treated_as_complete` | hindsight client module unavailable | optional dependency gate |
| `tests/plugins/memory/test_hindsight_provider.py::TestPrefetchServerRetainVisibility::test_transient_status_error_keeps_waiting` | hindsight client module unavailable | optional dependency gate |
| `tests/plugins/video_gen/test_fal_plugin.py::TestFamilyRouting::test_text_to_video_routes_to_text_endpoint` | text endpoint routing predicate false | optional FAL surface |
| `tests/plugins/video_gen/test_fal_plugin.py::TestFamilyRouting::test_image_to_video_routes_to_image_endpoint` | image endpoint routing predicate false | optional FAL surface |
| `tests/plugins/video_gen/test_fal_plugin.py::TestFamilyRouting::test_default_family_text_routing` | default-family text routing predicate false | optional FAL surface |
| `tests/plugins/video_gen/test_fal_plugin.py::TestFamilyRouting::test_unknown_family_falls_back_to_default` | unknown family fallback predicate false | optional FAL surface |
| `tests/plugins/video_gen/test_fal_plugin.py::TestFamilyRouting::test_premium_seedance_routing` | premium Seedance routing predicate false | optional FAL surface |
| `tests/run_agent/test_nous_fallback_unavailable.py::TestNousFallbackLocalAvailability::test_present_nous_token_allows_activation` | active provider is openai-codex, expected nous | provider-selection contract |
| `tests/run_agent/test_switch_model_reasoning_override.py::TestSwitchModelReasoningOverride::test_primary_runtime_includes_reasoning_config` | primary runtime lacks reasoning_config | runtime-config contract |
| `tests/run_agent/test_switch_model_reasoning_override.py::TestSwitchModelReasoningOverride::test_restore_primary_runtime_restores_reasoning` | reasoning restoration predicate false | runtime-config contract |
| `tests/run_agent/test_streaming.py::TestAnthropicStreamCallbacks::test_anthropic_stream_parser_valueerror_retries_before_delivery` | Anthropic SDK import unavailable | optional provider dependency |
| `tests/run_agent/test_streaming.py::TestAnthropicStreamCallbacks::test_generic_anthropic_valueerror_still_propagates_without_stream_retry` | Anthropic SDK import unavailable | optional provider dependency |
| `tests/run_agent/test_streaming.py::TestAnthropicStreamCallbacks::test_anthropic_eventless_sdk_assertion_normalized_to_empty_stream` | Anthropic SDK import unavailable | optional provider dependency |
| `tests/run_agent/test_run_agent.py::TestAnthropicInterruptHandler::test_interruptible_anthropic_interrupt_never_closes_shared_client` | Anthropic SDK import unavailable | optional provider dependency |
| `tests/tools/test_approval.py::TestDetectDangerousRm::test_nonrecursive_verification_artifact_cleanup_is_not_dangerous` | nonrecursive cleanup classified as root deletion | safety-classifier contract |
| `tests/tools/test_computer_use.py::TestCaptureAppFilterNoMatch::test_linux_default_capture_skips_gnome_shell_helper` | capture status 100, expected Linux status 200 | Linux-only desktop behavior on macOS |
| `tests/tools/test_daytona_environment.py::TestCwdResolution::test_default_cwd_resolves_home` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestCwdResolution::test_empty_home_keeps_default_cwd` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestPersistence::test_persistent_resumes_via_get` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestPersistence::test_non_persistent_skips_lookup` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestCleanup::test_persistent_cleanup_stops_sandbox` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestCleanup::test_cleanup_swallows_errors` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestExecute::test_basic_command` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestExecute::test_daytona_error_triggers_retry` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestResourceConversion::test_memory_converted_to_gib` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestResourceConversion::test_small_values_clamped_to_1` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestInterrupt::test_interrupt_stops_sandbox_and_returns_130` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestRetryExhausted::test_both_attempts_fail` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestEnsureSandboxReady::test_restarts_stopped_sandbox` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestEnsureSandboxReady::test_no_restart_when_running` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_daytona_environment.py::TestSyncSafety::test_single_upload_quotes_parent_path` | Daytona feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_file_tools.py::TestWriteFileHandler::test_writes_content` | expected write handler call absent | tool-handler contract |
| `tests/tools/test_file_tools.py::TestPatchHandler::test_replace_mode_calls_patch_replace` | expected patch replacement call absent | tool-handler contract |
| `tests/tools/test_image_generation.py::TestManagedGatewayErrorTranslation::test_4xx_translates_to_value_error_with_remediation` | FAL feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_image_generation.py::TestManagedGatewayErrorTranslation::test_non_http_exception_from_managed_bubbles_up` | FAL feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_managed_media_gateways.py::test_managed_fal_submit_uses_gateway_origin_and_nous_token` | FAL feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_modal_snapshot_isolation.py::test_modal_environment_migrates_legacy_snapshot_key_and_uses_snapshot_id` | Modal feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_modal_snapshot_isolation.py::test_resolve_modal_image_uses_snapshot_ids_and_registry_images` | Modal feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_execution_flag_detection.py::test_real_binaries_execute_leading_dash_program_payload[sort-args2-{bulk}-False]` | sort compress-program payload times out | macOS command behavior |
| `tests/tools/test_execution_flag_detection.py::test_real_binaries_execute_leading_dash_program_payload[man-args4-None-True]` | sort compress-program payload times out | macOS command behavior |
| `tests/tools/test_execution_flag_detection.py::test_real_binaries_execute_leading_dash_program_payload[man-args5-None-True]` | sort compress-program payload times out | macOS command behavior |
| `tests/tools/test_transcription_tools.py::TestTranscribeLocalExtended::test_config_device_and_compute_type_passed_to_whisper` | expected Whisper call absent | transcription tool contract |
| `tests/tools/test_video_generation_tool_surface_matrix.py::test_fal_text_only_routes_to_text_endpoint[ltx-2.3]` | FAL client package absent | optional dependency gate |
| `tests/tools/test_video_generation_tool_surface_matrix.py::test_fal_text_only_routes_to_text_endpoint[pixverse-v6]` | FAL client package absent | optional dependency gate |
| `tests/tools/test_video_generation_tool_surface_matrix.py::test_fal_text_only_routes_to_text_endpoint[veo3.1]` | FAL client package absent | optional dependency gate |
| `tests/tools/test_video_generation_tool_surface_matrix.py::test_fal_text_only_routes_to_text_endpoint[seedance-2.0]` | FAL client package absent | optional dependency gate |
| `tests/tools/test_video_generation_tool_surface_matrix.py::test_fal_text_only_routes_to_text_endpoint[kling-v3-4k]` | FAL client package absent | optional dependency gate |
| `tests/tools/test_video_generation_tool_surface_matrix.py::test_fal_text_only_routes_to_text_endpoint[happy-horse]` | FAL client package absent | optional dependency gate |
| `tests/tools/test_video_generation_tool_surface_matrix.py::test_tool_model_arg_overrides_config` | FAL route predicate false | optional FAL surface |
| `tests/tools/test_video_generation_tool_surface_matrix.py::test_tool_model_arg_with_image_url_routes_to_override_image_endpoint` | FAL route predicate false | optional FAL surface |
| `tests/tools/test_voice_mode.py::TestWSL2PowerShellFallback::test_powershell_pipeline_preserves_real_exit_status` | WSL/PowerShell fallback was not attempted | non-macOS platform behavior |
| `tests/tools/test_voice_mode.py::TestWSL2PowerShellFallback::test_wsl2_unique_temp_filename` | WSL temporary filenames were not captured | non-macOS platform behavior |
| `tests/tools/test_web_tools_config.py::TestParallelClientConfig::test_creates_client_with_key` | Parallel feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_web_tools_config.py::TestParallelClientConfig::test_singleton_returns_same_instance` | Parallel feature unavailable with lazy installs disabled | optional dependency gate |
| `tests/tools/test_wake_word.py::test_openwakeword_ensures_base_models_for_custom_path` | LiteRT wake-word backend unavailable | optional platform dependency |

## Candidate comparison rule

Compare a candidate only after repeating the same exact-tag-style setup:
the canonical runner, macOS/Python/uv provenance above, an isolated disposable
home, and independent reruns of every reported failure. A candidate may retain
only a listed reproducible node ID with the same normalized fingerprint and
classification. Any new node ID, changed fingerprint, lost interpreter
provenance, or non-reproducible failure is a regression or an investigation
blocker, not a baseline exception.

## Per-test-file final outcome summary

The parsed result records node IDs, so file outcome is aggregated by taking
each rerun node's portion before its first `::`. A file is a reproducible
failure when at least one of its nodes reran non-zero; all remaining canonical
runner files are final passes. The two nodes that reran zero are the two
excluded flaky files, and remain in the final-pass file count rather than the
failure count.

- Final pass, including the 2 excluded flaky files: **2,572 test files**.
  This is final file status only, not a count of passing test cases.
- Reproducible failure: **27 test files** with **68 failed nodes**.
- Total: **2,599 test files** (`2,572 + 27`).

The runner's 25,189 passed and 68 failed test-case totals are reported
separately above; passed cases inside the 27 failed files remain included in
the 25,189, so test-case totals must not be added to file-outcome counts.
