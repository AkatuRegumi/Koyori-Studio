from __future__ import annotations

"""Run-scoped assembly for the existing classic probe host capabilities.

No Runner, scheduler, SceneState or input authority is created here. Capture
uses the existing provider registry and WindowTarget authority; matching uses
the existing immutable-frame matchers.
"""
from math import dist
from pathlib import Path
from types import SimpleNamespace
import time

from automation_studio.capture_source_registry import CaptureSourceRegistry, NormalizedRoi, resolve_window_target
from automation_studio.capture_backend_product import CaptureSourceProviderAdapter
from automation_studio.io_transport_resources import CaptureProviderRegistry, CaptureTransportResource
from automation_studio.runtime_plan.capture_contract import FrameSnapshot, project_region_to_capture_space
from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider
from automation_studio.runtime_plan.headless_template_probe import (
    _frame_evidence_origin, match_template_on_headless_frame, match_multi_template_on_headless_frame,
)
from automation_studio.runtime_plan.headless_color_probe import (
    match_color_on_headless_frame, match_multi_color_on_headless_frame,
)
from automation_studio.runtime_plan.runner import (
    RuntimeProbeResult, _resource_value_for_binding, _source_region_for_node,
    _template_candidates_for_node, _run_watcher_probe,
)

CLASSIC_PROBE_OPS = frozenset({'template_match', 'multi_template_match', 'color_match',
    'multi_color_match', 'wait_template_match', 'wait_multi_template_match',
    'wait_color_match', 'wait_multi_color_match', 'minimap_grid_route'})
CLASSIC_WATCHER_OPS = frozenset('watcher_' + op for op in (
    'template_match', 'multi_template_match', 'color_match', 'multi_color_match'))


class CanonicalVisionCapture:
    """CaptureSource and WindowTarget ownership shared by synchronous vision probes."""

    def __init__(self, compiled, services, *, shared_capture=None, capture_provider=None):
        self.compiled, self.services = compiled, services
        self.shared_capture = shared_capture
        self.capture_provider = capture_provider
        self.providers = {}
        self.window_targets = {}
        self.owned = []
        self.capture_count = 0
        self.closed = False
        self._frame_cycle = None
        self._cycle_frames = {}

    @staticmethod
    def _source(node, plan):
        raw, resource_id = _resource_value_for_binding(plan, node, 'capture_source')
        raw = dict(raw or {})
        alias = str(raw.get('source', raw.get('source_type', '')) or '')
        # A resource.capture_source alias names the capture frame's space.
        # Probe coordinate_space is a *recognition result* setting, not proof
        # that screen pixels originated from a region-space capture provider.
        # Explicit formal source coordinate_space / space always wins.
        if alias in {'screen', 'screen_qt', 'screen_mss', 'screen_mss_headless', 'virtual_desktop'}:
            alias_space = 'screen'
        elif alias in {'window', 'window_client', 'wgc_window', 'bound_mss',
                       'mss_window_client', 'bound_auto', 'bound_auto_fast'}:
            alias_space = 'window_client'
        else:
            alias_space = 'screen'
        space = str(raw.get('coordinate_space', raw.get('space', alias_space)))
        if space == 'window':
            space = 'window_client'
        kind = str(raw.get('source_kind', 'window_client' if space == 'window_client' else 'virtual_desktop'))
        provider_id = str(raw.get('provider_id', '') or '')
        if not provider_id:
            if kind == 'window_client':
                provider_id = 'mss_window_client' if alias in {'bound_mss', 'mss_window_client'} else 'wgc_window'
            else:
                provider_id = 'screen_mss_headless'
        if alias and alias not in {'screen', 'screen_qt', 'screen_mss', 'screen_mss_headless',
                'virtual_desktop', 'window', 'window_client', 'bound_mss', 'mss_window_client',
                'wgc_window', 'bound_auto', 'bound_auto_fast'}:
            raise ValueError('CLASSIC_VISION_CAPTURE_SOURCE_UNSUPPORTED:' + alias)
        return raw, resource_id or '__default_screen', kind, space, provider_id

    def _window_target(self, source):
        binding_id = str(source.get('window_binding_id', '') or '')
        role = str(source.get('target_role', 'primary') or 'primary')
        key = ('binding', binding_id) if binding_id else ('role', role)
        if key not in self.window_targets:
            if binding_id:
                binding = CaptureSourceRegistry.from_project(
                    self.compiled.project).resolve_window_binding(binding_id).to_compiled_dict()
                window_service = self.services.capture_window_service
                if window_service is None:
                    from automation_studio.services.window_service import WindowService
                    window_service = WindowService()
                original = resolve_window_target(window_service, binding)
                expected = (original.hwnd, original.process_id)

                def resolve():
                    window = resolve_window_target(window_service, binding)
                    if (window.hwnd, window.process_id) != expected:
                        raise ValueError('CLASSIC_VISION_WINDOW_BINDING_CHANGED')
                    return window

                lease = None
            else:
                lease_provider = self.services.window_target_lease_provider
                validator = self.services.window_target_lease_validator
                if not callable(lease_provider) or not callable(validator):
                    raise ValueError('CLASSIC_VISION_WINDOW_TARGET_REQUIRED')
                lease = lease_provider(role)
                if lease is None:
                    raise ValueError('CLASSIC_VISION_WINDOW_TARGET_REQUIRED')

                def resolve():
                    window = validator(lease)
                    if window is None or window.hwnd != lease.resolved_hwnd:
                        raise ValueError('CLASSIC_VISION_WINDOW_LEASE_CHANGED')
                    return window

            self.window_targets[key] = (resolve, lease)
        resolve, lease = self.window_targets[key]
        return resolve(), lease

    def _provider(self, node, plan):
        raw, key, kind, space, provider_id = self._source(node, plan)
        if self.capture_provider is not None:
            provider = self.capture_provider
            source = getattr(provider, 'compiled_source', {})
            if raw.get('source_id') and source and raw['source_id'] != source.get('source_id'):
                raise ValueError('VISION_CAPTURE_SOURCE_MISMATCH:' + node.id)
            if not raw and source:
                return provider, source, source['coordinate_space']
            return provider, raw, space
        if key in self.providers:
            provider, lease = self.providers[key]
        else:
            lease = None
            shared_provider = getattr(self.shared_capture, 'provider', None)
            shared_source = getattr(shared_provider, 'compiled_source', {})
            if (shared_provider is not None and raw.get('source_id')
                    and shared_source.get('source_id') == raw['source_id']):
                self.providers[key] = shared_provider, getattr(shared_provider, 'resolved_window_lease', None)
                return shared_provider, raw, space
            if kind == 'virtual_desktop' and space == 'screen' and provider_id == 'screen_mss_headless':
                provider = self.services.mss_capture_provider or ScreenMssHeadlessCaptureProvider()
            else:
                window = None
                if kind == 'window_client':
                    window, lease = self._window_target(raw)
                    if not window.hwnd:
                        raise ValueError('CLASSIC_VISION_WINDOW_TARGET_INVALID:' + str(node.id))
                registry = self.services.capture_provider_registry or CaptureProviderRegistry.default()
                transport = CaptureTransportResource(transport_id='classic:' + key,
                    provider_id=provider_id, enabled=True, allow_real_capture=True,
                    fallback_policy='none', settings={}, resource_revision='runtime-classic')
                provider = registry.create(transport, perception={'coordinate_space': space,
                    'capture_backend': {'provider_id': provider_id, 'enabled': True,
                        'allow_real_capture': True, 'allow_fallback': False}},
                    binding=SimpleNamespace(window_hwnd=window.hwnd if window else 0,
                                            window_title=window.title if window else ''),
                    source_kind=kind, coordinate_space=space,
                    window_service=self.services.capture_window_service,
                    windows_capture_module=self.services.windows_capture_module,
                    mss_provider=self.services.mss_capture_provider)
            # Retain ownership before availability/adapter validation can fail.
            # A rejected materialization must close the provider it allocated.
            self.owned.append(provider)
            available = getattr(provider, 'is_available', None)
            if callable(available) and not available():
                raise ValueError('CLASSIC_VISION_CAPTURE_UNAVAILABLE:' + provider_id)
            # The headless screen provider yields ScreenHeadlessCaptureResult,
            # not FrameSnapshot. _capture already unwraps its frame; canonical
            # OCR cropping and classic matchers preserve BGRA/stride/lineage.
            # CaptureSourceProviderAdapter only accepts FrameSnapshot-producing
            # providers and must not own this envelope-returning source.
            if not (kind == 'virtual_desktop' and space == 'screen'
                    and provider_id == 'screen_mss_headless'):
                provider = CaptureSourceProviderAdapter(provider,
                    compiled_source={'source_id': raw.get('source_id', key), 'source_kind': kind,
                        'coordinate_space': space, 'target_role': raw.get('target_role', ''),
                        'normalized_roi': NormalizedRoi.from_value(raw.get('roi')).to_dict()},
                    compiled_window_binding={}, resolved_window=window if kind == 'window_client' else None,
                    resolved_window_lease=lease,
                    window_target_lease_validator=self.services.window_target_lease_validator,
                    window_service=self.services.capture_window_service,
                    materialization_id='classic:' + str(raw.get('source_id', key)))
                self.owned[-1] = provider
            self.providers[key] = provider, lease
        if lease is not None:
            current = self.services.window_target_lease_validator(lease)
            expected = int(getattr(lease, 'resolved_hwnd', 0) or 0)
            if current is None or int(getattr(current, 'hwnd', 0) or 0) != expected:
                raise ValueError('CLASSIC_VISION_WINDOW_LEASE_CHANGED')
        if kind == 'window_client' and raw.get('window_binding_id'):
            self._window_target(raw)
        return provider, raw, space

    def preflight(self, node, plan):
        """Resolve dependencies without acquiring a frame or running a node."""
        self._provider(node, plan)

    def _capture(self, node, plan, *, cycle_id=None, fresh=False, active_target_client=None):
        from automation_studio.canonical_ocr_product import crop_frame_snapshot_to_region
        provider, source, space = self._provider(node, plan)
        region = _source_region_for_node(plan, node)
        roi = NormalizedRoi.from_value(source.get('roi'))
        client = None
        handoff_client = bool(active_target_client is not None and node.params.get("active_target_client"))
        if not handoff_client and region and {space, region['coordinate_space']} == {'screen', 'window_client'}:
            window, _ = self._window_target(source)
            if space == 'window_client' and window.hwnd != provider.resolved_window.hwnd:
                raise ValueError('CLASSIC_VISION_WINDOW_BINDING_CHANGED')
            client = window.client_rect
        screen_crop = None
        if (client is not None and space == 'screen' and cycle_id is None and roi == NormalizedRoi()
                and not isinstance(provider, CaptureSourceProviderAdapter)):
            screen_crop = project_region_to_capture_space(region, capture_space=space, client_rect=client)
        if cycle_id != self._frame_cycle:
            self._frame_cycle = cycle_id
            self._cycle_frames.clear()
        frame = self._cycle_frames.get(id(provider)) if cycle_id is not None else None
        target_context = None
        if node.params.get("active_target_client"):
            handoff = getattr(provider, "desktop_handoff", None)
            target_context = (
                active_target_client() if handoff_client
                else handoff.observation_context() if handoff is not None else None
            )
            if not target_context:
                raise ValueError("DESKTOP_HANDOFF_ACTIVE_TARGET_REQUIRED")
        if frame is None:
            self.capture_count += 1
            fresh_request = (
                {"require_fresh_frame": True}
                if (fresh and getattr(provider, "provider_id", "") == "wgc_window")
                or node.params.get("_corridor_watch") or (
                    node.op == "minimap_grid_route" and node.params.get("require_fresh_frame")
                ) else {}
            )
            value = provider.capture_frame(region=screen_crop, frame_id=self.capture_count, **fresh_request)
            frame = value if isinstance(value, FrameSnapshot) else getattr(value, 'frame', None)
            if not isinstance(frame, FrameSnapshot) or not bool(getattr(value, 'ok', True)) or bool(getattr(value, 'synthetic_fallback', False)):
                raise ValueError('CLASSIC_VISION_CAPTURE_FAILED:' + str(getattr(value, 'error', 'frame unavailable')))
            if cycle_id is not None:
                self._cycle_frames[id(provider)] = frame
        if frame.coordinate_space != space:
            raise ValueError('CLASSIC_VISION_FRAME_COORDINATE_MISMATCH')
        if roi != NormalizedRoi() and not isinstance(provider, CaptureSourceProviderAdapter):
            x, y, width, height = roi.pixel_rect(frame.width, frame.height)
            offset = tuple(frame.region or (0, 0, frame.width, frame.height))
            frame = crop_frame_snapshot_to_region(frame, region=(x+offset[0], y+offset[1], width, height), coordinate_space=space)
        if region and screen_crop is None and not handoff_client:
            origin = tuple(frame.region[:2]) if frame.region else (0, 0)
            frame = crop_frame_snapshot_to_region(frame,
                region=project_region_to_capture_space(region, capture_space=space, frame_origin=origin,
                                                       client_rect=client), coordinate_space=space)
        if target_context is not None:
            if any(frame.metadata.get(key) != value for key, value in target_context.items()):
                raise ValueError("DESKTOP_HANDOFF_FRAME_TARGET_CHANGED")
            bounds = tuple(map(int, target_context["target_handoff_client_rect"].split(",")))
            frame = crop_frame_snapshot_to_region(frame, region=bounds, coordinate_space="screen")
            if handoff_client and region:
                x, y, width, height = bounds
                client = SimpleNamespace(left=x, top=y, width=width, height=height)
                frame = crop_frame_snapshot_to_region(frame, coordinate_space="screen",
                    region=project_region_to_capture_space(
                        region, capture_space="screen", frame_origin=(x, y), client_rect=client,
                    ))
        return frame

    def close(self):
        self.closed = True
        self._cycle_frames.clear()
        errors = []
        seen = set()
        for provider in self.owned:
            if id(provider) in seen:
                continue
            seen.add(id(provider))
            close = getattr(provider, 'close', None)
            if callable(close):
                try:
                    close()
                except Exception as exc:
                    errors.append(f'{type(exc).__name__}:{exc}')
        if errors:
            raise RuntimeError('CLASSIC_VISION_CLOSE_FAILED:' + '|'.join(errors))


class ClassicVisionProduct(CanonicalVisionCapture):
    def __init__(self, compiled, services, *, cancelled=lambda: False, shared_capture=None, wait=time.sleep):
        super().__init__(compiled, services, shared_capture=shared_capture)
        self.cancelled = cancelled
        self.wait = wait
        self.watcher_states = {}
        self.calls = 0

    def _once(self, node, plan, *, cycle_id=None):
        frame = self._capture(node, plan, cycle_id=cycle_id,
                              fresh=node.op == 'template_match' and node.params.get('require_fresh_frame', False))
        op = node.op.removeprefix('watcher_').removeprefix('wait_')
        if op in {'color_match', 'multi_color_match'}:
            matcher = match_multi_color_on_headless_frame if op == 'multi_color_match' else match_color_on_headless_frame
            result = matcher(frame, node, plan)
        elif op == 'minimap_grid_route':
            from automation_studio.minimap_grid_navigation import classify_minimap_grid_on_frame
            compiled_minimap = node.params.get('compiled_minimap_grid_profile') or {}
            profile = compiled_minimap.get('profile')
            if not isinstance(profile, dict):
                raise ValueError('CLASSIC_VISION_MINIMAP_PROFILE_REQUIRED:' + str(node.id))
            observed = classify_minimap_grid_on_frame(frame, profile)
            result = RuntimeProbeResult(
                True,
                True,
                'MINIMAP_GRID_OBSERVED',
                {
                    'result_type': 'minimap_grid_route',
                    'ok': True,
                    'matched': True,
                    'hit': True,
                    'coordinate_space': frame.coordinate_space,
                    'minimap_observed': observed,
                },
            )
        else:
            candidates = _template_candidates_for_node(node, plan)
            for candidate in candidates:
                path = Path(str(candidate.get('path', '')))
                if not path.is_absolute():
                    path = self.compiled.source_path.parent/path
                candidate['path'] = str(path.resolve())
            kwargs = dict(frame=frame, threshold=float(node.params.get('threshold', .85)), node_id=node.id)
            if op == 'multi_template_match':
                matched = match_multi_template_on_headless_frame(**kwargs, candidates=candidates,
                    selection_mode=str(node.params.get('selection_mode', 'priority_then_score')))
            else:
                if not candidates:
                    raise ValueError('CLASSIC_VISION_TEMPLATE_REQUIRED:' + str(node.id))
                matched = match_template_on_headless_frame(**kwargs, template_path=candidates[0]['path'],
                    require_unique=node.params.get('require_unique', False))
            result = RuntimeProbeResult(matched.ok, matched.matched, matched.detail, matched.recognition_result)
        recognition = dict(result.recognition_result or {})
        corridor_watch = node.params.get("_corridor_watch")
        if result.ok and corridor_watch:
            from automation_studio.minimap_grid_navigation import classify_minimap_grid_on_frame, plan_minimap_route

            profile = corridor_watch["profile"]
            observed = classify_minimap_grid_on_frame(frame, profile)
            routed = plan_minimap_route(observed, profile, previous_layout_id=corridor_watch["layout_id"])
            player_point = observed.get("corridor_player_position_px")
            point = recognition.get("point")
            room_changed = bool(routed["ok"] and routed["current_cell"] != corridor_watch["origin"])
            near_target = bool(
                routed["ok"] and result.matched and player_point and point
                and dist(player_point, (point["x"], point["y"])) <= 72
            )
            recognition["corridor_watch"] = {
                "room_changed": room_changed, "near_target": near_target,
                "current_cell": routed["current_cell"], "layout_id": routed["layout_id"],
                "relative_position_px": routed.get("corridor_relative_position_px"),
            }
            ready = near_target if corridor_watch.get("near_only") else result.matched and routed["ok"]
            result = RuntimeProbeResult(result.ok, room_changed or ready, result.detail, recognition)
        recognition.update(evidence_origin=_frame_evidence_origin(frame), source_node=node.id,
            source_port='result', op=node.op, frame_id=str(frame.frame_id),
            captured_at_monotonic=frame.captured_at_monotonic,
            capture_source=dict(self._source(node, plan)[0]),
            source_region={'x': frame.region[0], 'y': frame.region[1],
                'width': frame.width, 'height': frame.height, 'coordinate_space': frame.coordinate_space}
                if frame.region else None)
        if frame.timestamp:
            recognition['created_at'] = frame.timestamp
        if node.op in CLASSIC_WATCHER_OPS:
            recognition.update(result_type=node.op, watcher_v2=True,
                watcher_name=str(node.params.get('watcher_name', node.id)))
        metadata = dict(recognition.get('metadata', {}) or {})
        metadata.update(evidence_origin=recognition['evidence_origin'], mock=False,
            frame_id=frame.frame_id, frame_manifest=frame.to_manifest(include_data=False))
        recognition['metadata'] = metadata
        return RuntimeProbeResult(result.ok, result.matched, result.detail, recognition, frame)

    def observe_once(self, node, plan):
        """Global Watcher's existing scheduler owns cadence/stability/cooldown."""
        if self.closed or self.cancelled():
            return RuntimeProbeResult(False, False, 'CLASSIC_VISION_CANCELLED')
        try:
            return self._once(node, plan)
        except Exception as exc:
            return RuntimeProbeResult(False, False, f'CLASSIC_VISION_PROBE_FAILED:{type(exc).__name__}:{exc}')

    def observe_global(self, node, plan, *, cycle_id):
        """Share one source frame within the existing scheduler's bounded cycle."""
        if self.closed or self.cancelled():
            return RuntimeProbeResult(False, False, 'CLASSIC_VISION_CANCELLED')
        try:
            return self._once(node, plan, cycle_id=cycle_id)
        except Exception as exc:
            return RuntimeProbeResult(False, False, f'CLASSIC_VISION_PROBE_FAILED:{type(exc).__name__}:{exc}')

    def __call__(self, node, plan):
        if self.closed:
            return RuntimeProbeResult(False, False, 'CLASSIC_VISION_CLOSED')
        self.calls += 1
        started = time.monotonic()
        watcher = node.op in CLASSIC_WATCHER_OPS
        waiting = watcher or node.op.startswith('wait_')
        if watcher:
            frame = None

            def observe():
                nonlocal frame
                result = self._once(node, plan)
                frame = result.frame
                if not result.ok:
                    raise ValueError(result.detail)
                rec = dict(result.recognition_result or {})
                rec.update(result_type=node.op, watcher_name=str(node.params.get('watcher_name', node.id)),
                           watcher_v2=True)
                return result.matched, result.detail, rec
            try:
                hit, detail, rec = _run_watcher_probe(node, plan, observation=observe,
                    cancelled=self.cancelled, wait=self.wait, watcher_states=self.watcher_states)
                return RuntimeProbeResult(rec.get('watcher_outcome') != 'cancelled', hit, detail, rec, frame)
            except Exception as exc:
                return RuntimeProbeResult(False, False, f'CLASSIC_VISION_PROBE_FAILED:{type(exc).__name__}:{exc}')
        timeout = max(0., float(node.params.get('timeout', 0.) or 0.)) if waiting else 0.
        interval = max(.001, min(1., float(node.params.get('interval', .05) or .001)))
        stable = max(1, int(node.params.get('stable_hits', 1) or 1)) if watcher else 1
        hits = 0
        attempts = 0
        first_score = None
        while True:
            if self.cancelled():
                return RuntimeProbeResult(False, False, 'CLASSIC_VISION_CANCELLED')
            try:
                result = self._once(node, plan)
            except Exception as exc:
                return RuntimeProbeResult(False, False, f'CLASSIC_VISION_PROBE_FAILED:{type(exc).__name__}:{exc}')
            attempts += 1
            if waiting and attempts == 1:
                first_score = (result.recognition_result or {}).get('score')
            hits = hits + 1 if result.ok and result.matched else 0
            matched = hits >= stable
            if matched or not result.ok or time.monotonic() >= started+timeout or attempts >= 10000:
                rec = dict(result.recognition_result or {})
                if watcher:
                    rec.update(result_type=node.op, watcher_name=str(node.params.get('watcher_name', node.id)),
                        watcher_v2=True, watcher_outcome='found' if matched else 'timeout',
                        watcher_attempts=attempts, watcher_elapsed_ms=(time.monotonic()-started)*1000,
                        stable_hits_required=stable, stable_hits_current=hits, observed_present=matched,
                        armed=True, suppressed_by_cooldown=False, suppressed_by_disarmed=False)
                rec.update(matched=matched, hit=matched)
                detail = result.detail
                ok = result.ok
                if waiting:
                    rec.update(probe_attempts=attempts, probe_elapsed_ms=(time.monotonic()-started)*1000,
                               wait_first_score=first_score)
                    if not matched and result.ok:
                        rec['probe_outcome'] = 'attempt_limit' if attempts >= 10000 and time.monotonic() < started+timeout else 'timeout'
                        detail = 'CLASSIC_VISION_WAIT_' + rec['probe_outcome'].upper() + ':' + detail
                        if rec['probe_outcome'] == 'attempt_limit':
                            ok = False
                return RuntimeProbeResult(ok, matched, detail, rec, result.frame)
            self.wait(min(interval, max(0., started+timeout-time.monotonic())))

    def summary(self):
        return {'schema': 'canonical_classic_vision_product_v0_1', 'calls': self.calls,
            'capture_count': self.capture_count, 'provider_count': len(self.providers),
            'closed': self.closed, 'mock_fallback': False, 'input_authority': False,
            'second_runner': False}


def materialize_classic_vision_product(compiled, services, *, cancelled=lambda: False, shared_capture=None, wait=time.sleep):
    nodes = [n for n in compiled.plan.nodes if n.enabled and (
        n.op in CLASSIC_PROBE_OPS and services.probe_executor is None or
        n.op in CLASSIC_WATCHER_OPS and services.watcher_probe_executor is None)]
    if not nodes:
        return None
    settings = compiled.plan.settings
    template_only = all('template' in n.op and n.op not in CLASSIC_WATCHER_OPS for n in nodes)
    if not (settings.get('real_perception') or settings.get('real_input')):
        # Default input simulation is not implicit desktop-capture consent.
        # Without an explicit source (or host executor), retain the existing
        # missing-capability rejection instead of reading an arbitrary screen.
        if template_only or any(_resource_value_for_binding(compiled.plan, n, 'capture_source')[0] is None for n in nodes):
            return None
    # Preserve the established template-only headless route. Color and Watcher
    # assembly is the missing part; mixed classic families share one executor.
    if template_only and all(ClassicVisionProduct._source(n, compiled.plan)[3:] == ('screen', 'screen_mss_headless')
           and not n.params.get('active_target_client')
           and (_source_region_for_node(compiled.plan, n) or {}).get('coordinate_space', 'screen') == 'screen'
           for n in nodes):
        return None
    runtime = ClassicVisionProduct(compiled, services, cancelled=cancelled, shared_capture=shared_capture, wait=wait)
    try:
        for node in nodes:
            runtime.preflight(node, compiled.plan)
    except Exception as exc:
        try:
            runtime.close()
        except Exception as cleanup:
            exc.add_note(f'CLASSIC_VISION_PREFLIGHT_CLEANUP_FAILED:{type(cleanup).__name__}:{cleanup}')
        raise
    return runtime
