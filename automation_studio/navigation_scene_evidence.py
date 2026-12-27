"""Read-only relative-position admission over the existing accepted scene.

Temporal owns observation tracks. Navigation may certify a run-local migration
between them; it never edits tracks, captures frames, or grants input permission.
Pixel observation identity and declared world position reference are separate.
This gate certifies neither obstacle-free paths nor world-to-pixel projection.
"""
from collections.abc import Mapping
from copy import deepcopy
import json
import math

from automation_studio.scene_state_source import (
    DEFAULT_SCENE_STATE_MAX_AGE_MS,
    project_scene_state_age_validity,
)

# Graph/branch SceneState TTLs (e.g. 2000ms across room waits) must never grant
# spatial motion-control authority to a multi-second-old coordinate snapshot.
CONTROL_NAVIGATION_MAX_SCENE_AGE_MS = 600
from automation_studio.temporal_scene_state import (
    CARDINAL_TARGET_DIRECTIONS,
    NEAREST_TO_PLAYER,
    directional_target_candidates,
    nearest_target_key,
    project_selected_role_entity,
)
from automation_studio.temporal_scene_state import visual_identity_similarity


def _directional_scene_targets(candidates, player_position, entity_role, selection):
    selector = selection.get('entity_selector')
    return directional_target_candidates(
        (candidate for candidate in candidates
         if selector in (None, entity_role) or candidate['entity_id'].split(':', 1)[0] == selector),
        player_position, selection['direction'], position_of=lambda item: item['position'],
    )


def _source_navigation_identity(scene, source):
    observation=scene['perception'].get('observation_manifest', {})
    if observation.get('sources'):
        from automation_studio.intent_arbiter import scene_identity_from_scene_state
        identity=scene_identity_from_scene_state(scene)
        identity.pop('observation_id')
        sources=list(observation['sources'].values())
        identity.update(window_hwnd=int(sources[0]['window_hwnd']),
            source_geometry={name:{key:meta.get(key) for key in ('window_hwnd','content_size','coordinate_region')}
                             for name,meta in observation['sources'].items()},
            scene_context={key:scene.get(key,'') for key in ('scene_id','room_id','phase_id')})
        if scene.get('coordinate_reference'):
            identity['coordinate_reference']=deepcopy(scene['coordinate_reference'])
        return identity
    frame = scene['perception']['frame_manifest']
    metadata = frame.get('metadata', {})
    metadata = metadata if isinstance(metadata, Mapping) else {}
    keys = ('materialization_id', 'source_generation', 'backend_generation',
            'device_generation', 'window_generation', 'coordinate_space')
    identity = {key: source[key] for key in keys}
    identity.update({key: frame.get(key) for key in ('width', 'height', 'roi')})
    identity.update(window_hwnd=int(metadata.get('captured_window_hwnd', 0)),
        roi=metadata.get('normalized_roi', {}), source_full_size=metadata.get('source_full_size', []),
        model_bindings=source.get('model_bindings', []),
        scene_context={key: scene.get(key, '') for key in ('scene_id', 'room_id', 'phase_id')})
    target_role = scene.get('navigation', {}).get('target_entity_role', 'target')
    target_selection = scene['perception']['temporal_scene_state'].get('role_selections', {}).get(target_role, {})
    if target_selection.get('selection_scope'):
        identity['target_selection_scope'] = target_selection['selection_scope']
    if target_selection.get('entity_selector'):
        identity.update(target_entity_role=target_role, target_entity_selector=target_selection['entity_selector'])
    if target_selection.get('selection_rule'):
        identity['target_selection_rule'] = target_selection['selection_rule']
    if scene.get('coordinate_space') == 'world':
        identity.update(position_coordinate_space='world', coordinate_reference=deepcopy(scene['coordinate_reference']),
                        structured_sources=source.get('structured_sources', []))
    return identity


def inspect_navigation_scene(scene, *, now_ms, expected_identity=None,
                             require_scene_context=False, context_use="control",
                             require_target_entity=True, allow_target_occlusion=False,
                             inspect_player_occlusion=False):
    """Inspect current evidence; preview is a read-only consumer, never a grant.

    The existing classifier maps observed signals to author-declared labels.
    Its confirmation/freshness proves a context candidate, not discrimination
    between real rooms. No current contract issues a validated room identity;
    strict context-dependent control must therefore remain unproven. Do not
    trust a JSON qualification flag, a label prefix or Blueprint metadata.
    """
    if context_use not in {"control", "preview"}:
        raise ValueError("unsupported navigation context use")
    scene = scene if isinstance(scene, Mapping) else {}
    perception = scene.get('perception', {})
    perception = perception if isinstance(perception, Mapping) else {}
    frame = perception.get('frame_manifest', {})
    frame = frame if isinstance(frame, Mapping) else {}
    observation=perception.get('observation_manifest', {})
    independent=bool(observation.get('sources') and observation.get('observation_id'))
    result = {'ok': False, 'reason': 'NAVIGATION_EVIDENCE_UNKNOWN',
              'frame_id': str(scene.get('frame_id', '')), 'identity': {},
              'coordinate_space': str(scene.get('coordinate_space', '')),
              'capture_backend': str(frame.get('backend_id', '')),
              'input_authority': False, 'world_navigation_proven': False,
              'context_use': context_use, 'scene_identity_proven': False,
              'scene_context_qualification': 'NOT_REQUESTED'}

    def reject(reason):
        result['reason'] = reason
        return result

    validity = project_scene_state_age_validity(
        scene,
        now_ms=now_ms,
        max_age_ms=CONTROL_NAVIGATION_MAX_SCENE_AGE_MS if context_use == "control" else DEFAULT_SCENE_STATE_MAX_AGE_MS,
    )
    result['freshness'] = validity.to_dict()
    if not validity.is_current:
        return reject('NAVIGATION_SCENE_NOT_CURRENT')
    if perception.get('scene_state_consumes_only_accepted_resolved_evidence') is not True:
        return reject('NAVIGATION_ACCEPTED_EVIDENCE_REQUIRED')
    if not independent and (not result['frame_id'] or str(frame.get('frame_id', '')) != result['frame_id']):
        return reject('NAVIGATION_FRAME_MISMATCH')
    from automation_studio.position_reference import coordinate_reference, observation_coordinate_space
    try:
        reference = coordinate_reference(result['coordinate_space'], scene.get('coordinate_reference'))
        observation_space = observation_coordinate_space(result['coordinate_space'], reference,
            str(perception.get('observation_coordinate_space', '')))
    except ValueError:
        return reject('NAVIGATION_COORDINATE_REFERENCE_INVALID')
    if not result['coordinate_space'] or (observation.get('coordinate_space') != result['coordinate_space']
            if independent else frame.get('coordinate_space') != observation_space):
        return reject('NAVIGATION_COORDINATE_SPACE_MISMATCH')
    temporal = perception.get('temporal_scene_state', {})
    temporal = temporal if isinstance(temporal, Mapping) else {}
    source = temporal.get('source_identity', {})
    source = source if isinstance(source, Mapping) else {}
    if temporal.get('ok') is not True or str(temporal.get('frame_id', '')) != result['frame_id']:
        return reject('NAVIGATION_TEMPORAL_CURRENT_FRAME_REQUIRED')
    keys = ('materialization_id', 'source_generation', 'backend_generation',
            'device_generation', 'window_generation', 'coordinate_space')
    for key in (('materialization_id','coordinate_space') if independent else keys):
        if not source.get(key) or source.get(key) != (observation if independent else frame).get(key):
            return reject('NAVIGATION_SOURCE_IDENTITY_INCOMPLETE_OR_MISMATCH')
    if source.get('coordinate_reference', {}) != reference:
        return reject('NAVIGATION_COORDINATE_REFERENCE_MISMATCH')
    # Resizing or cropping is not identity-preserving for pixel distances.
    try:
        identity = _source_navigation_identity(scene, source)
    except (ValueError, TypeError):
        return reject('NAVIGATION_WINDOW_IDENTITY_REQUIRED')
    if identity['window_hwnd'] <= 0:
        return reject('NAVIGATION_WINDOW_IDENTITY_REQUIRED')
    if require_scene_context:
        classifier=perception.get('scene_context_classifier') or {}
        activation=classifier.get('activation_context') or {}
        if not any(identity['scene_context'].values()) or activation.get('fresh') is not True:
            return reject('NAVIGATION_SCENE_CONTEXT_REQUIRED')
        result['scene_context_qualification'] = 'VISUAL_CONTEXT_CANDIDATE_ONLY'
        if context_use == "control":
            return reject('NAVIGATION_SCENE_IDENTITY_UNPROVEN')
    records = {r.get('evidence_id'): r for r in perception.get('resolved_evidence', [])
               if isinstance(r, Mapping) and r.get('status') == 'accepted'}
    entities = scene.get('entities', [])
    if not isinstance(entities, (list, tuple)):
        return reject('NAVIGATION_ENTITIES_REQUIRED')
    player = scene.get('player') or {}
    navigation = scene.get('navigation') or {}
    target_role = navigation.get('target_entity_role', 'target')

    def is_current(entity):
        return (entity.get('visible') is True and entity.get('missing_frames', 0) == 0
                and (entity.get('last_seen_observation_id') == observation.get('observation_id')
                     if independent else str(entity.get('last_seen_frame_id', '')) == result['frame_id']))

    def unavailable(role, reason):
        if not (allow_target_occlusion and expected_identity and require_target_entity
                and result['coordinate_space'] == 'window_client'):
            return reject(reason)
        # Only target-specific selection state may vanish during an occlusion.
        # Capture lineage, geometry, task context and any visible player track
        # still belong to the existing navigation identity.
        omitted = {'target_track_id', 'target_selection_scope', 'target_entity_role', 'target_entity_selector',
                   'target_selection_rule'}
        if role == 'player':
            if any(isinstance(entity, Mapping) and entity.get('role') == target_role and is_current(entity)
                   for entity in entities):
                return reject(reason)
            omitted.add('player_track_id')
        observed_identity = {key: value for key, value in identity.items() if key not in omitted}
        expected = {key: value for key, value in expected_identity.items() if key not in omitted}
        if observed_identity != expected:
            if (
                role == 'target'
                and {k: v for k, v in observed_identity.items() if k != 'player_track_id'}
                == {k: v for k, v in expected.items() if k != 'player_track_id'}
            ):
                result['latched_target_transition'] = True
                return reject('NAVIGATION_TARGET_MISSING')
            return reject('NAVIGATION_TASK_IDENTITY_CHANGED')
        if role == 'player':
            result['latched_target_transition'] = True
            return reject('NAVIGATION_TARGET_MISSING')
        result.update(ok=True, reason='NAVIGATION_CURRENT_PLAYER_LATCHED_TARGET',
                      identity=observed_identity, target_latched=True)
        return result

    required_roles = [('player', player.get('position'))]
    if require_target_entity:
        required_roles.append(('target', navigation.get('target_position')))
    missing_player_frames = 0
    for role, projected in required_roles:
        entity_role = target_role if role == 'target' else role
        candidates = [e for e in entities if isinstance(e, Mapping) and e.get('role') == entity_role]
        selection = temporal.get('role_selections', {}).get(entity_role)
        entity = project_selected_role_entity(entities, entity_role, selection)
        if (inspect_player_occlusion and role == 'player' and expected_identity
                and require_target_entity and result['coordinate_space'] == 'window_client'
                and not any(is_current(candidate) for candidate in candidates)):
            track_id = expected_identity['player_track_id']
            retained = next((track for track in temporal.get('temporarily_lost_tracks', [])
                             if track['track_id'] == track_id and track['role'] == 'player'), None)
            if retained and selection and selection.get('track_id') == track_id:
                missing_player_frames = retained['missing_frames']
                identity['player_track_id'] = track_id
                continue
        if not candidates:
            return unavailable(role, 'NAVIGATION_' + role.upper() + '_MISSING')
        # A sticky Temporal role selection is evidence of continuity, not proof
        # that a single-role navigation task can distinguish two simultaneously
        # visible, current candidates.  Do not turn that selection into input
        # authority when the observed target/player is ambiguous.
        current_candidates = [candidate for candidate in candidates if is_current(candidate)]
        if missing_player_frames and len(current_candidates) > 1:
            return reject('NAVIGATION_TARGET_AMBIGUOUS')
        direction = selection.get('direction') if role == 'target' and selection else None
        selector = selection.get('entity_selector') if role == 'target' and selection else None
        nearest = role == 'target' and selection and selection.get('selection_rule') == NEAREST_TO_PLAYER
        directional_start = expected_identity is None and bool(direction)
        if directional_start:
            current_candidates = _directional_scene_targets(
                current_candidates, player.get('position'), entity_role, selection,
            )
        elif role == 'target' and expected_identity and (direction or selector or nearest):
            track = expected_identity.get('target_track_id')
            current_candidates = [
                candidate for candidate in current_candidates
                if candidate.get('track_id') == track
            ]
        elif (
            role == 'target'
            and expected_identity is not None
            and expected_identity.get('target_track_id')
            and entity is not None
            and entity.get('track_id') == expected_identity['target_track_id']
            and is_current(entity)
            and entity.get('continuity') == 'continued'
            and int(entity.get('consecutive_hits', 0) or 0) >= 2
        ):
            # An already-locked, continuously visible target track remains unambiguous
            # when an unrelated distractor of the same role enters later. Initial
            # multi-target frames and post-occlusion reacquisition still fail closed.
            current_candidates = [
                candidate for candidate in current_candidates
                if candidate.get('track_id') == expected_identity['target_track_id']
            ]
        if not expected_identity and selector not in (None, entity_role):
            current_candidates = [candidate for candidate in current_candidates
                                  if candidate['entity_id'].split(':', 1)[0] == selector]
        if nearest and expected_identity is None and current_candidates:
            chosen = min(current_candidates, key=lambda item: nearest_target_key(
                item['position'], player['position'], item['confidence'], item['track_id']))
            if entity != chosen:
                return reject('NAVIGATION_TARGET_NOT_CURRENT_TRACK')
            current_candidates = [chosen]
        if len(current_candidates) > 1:
            return reject('NAVIGATION_' + role.upper() + '_AMBIGUOUS')
        if directional_start and entity is not None and entity not in current_candidates:
            return reject('NAVIGATION_TARGET_OUTSIDE_DIRECTION')
        if entity is None:
            if selection and selection.get('continuity') == 'temporarily_lost' and not selection.get('visible'):
                reason = 'NAVIGATION_' + role.upper() + '_NOT_CURRENT_TRACK'
                return reject(reason) if current_candidates else unavailable(role, reason)
            if direction in CARDINAL_TARGET_DIRECTIONS and not _directional_scene_targets(
                candidates, player.get('position'), entity_role, selection,
            ):
                return unavailable(role, 'NAVIGATION_TARGET_MISSING')
            return reject('NAVIGATION_' + role.upper() + '_AMBIGUOUS')
        if not is_current(entity) or not entity.get('track_id') or not entity.get('entity_id'):
            reason = 'NAVIGATION_' + role.upper() + '_NOT_CURRENT_TRACK'
            return reject(reason) if current_candidates else unavailable(role, reason)
        point = entity.get('position')
        if reference and (entity.get('coordinate_space') != result['coordinate_space']
                          or entity.get('coordinate_reference') != reference):
            return reject('NAVIGATION_ENTITY_COORDINATE_REFERENCE_MISMATCH')
        if not isinstance(point, Mapping) or projected != point:
            return reject('NAVIGATION_POSITION_PROJECTION_MISMATCH')
        try:
            if any(isinstance(point.get(k), bool) or not math.isfinite(float(point[k])) for k in ('x', 'y')):
                return reject('NAVIGATION_POSITION_INVALID')
        except (KeyError, ValueError, TypeError):
            return reject('NAVIGATION_POSITION_INVALID')
        evidence_ids = entity.get('evidence_ids', [])
        if not evidence_ids or any(eid not in records for eid in evidence_ids):
            return reject('NAVIGATION_ENTITY_EVIDENCE_MISSING')
        for eid in evidence_ids:
            record = records[eid]
            if ((record.get('observation_id') != observation['observation_id'] if independent
                    else str(record.get('frame_id', '')) != result['frame_id'])
                    or record.get('coordinate_space') != result['coordinate_space']
                    or record.get('semantic_role') != entity_role
                    or record.get('entity_id') != entity.get('entity_id')
                    or record.get('resolved_position') != point
                    or record.get('coordinate_reference', {}) != reference
                    or (not independent and any(record.get(k) != source[k] for k in keys if k != 'coordinate_space'))):
                return reject('NAVIGATION_ENTITY_LINEAGE_MISMATCH')
            if independent:
                for provenance in record.get('source_provenance',[]):
                    meta=provenance.get('structured_state')
                    if meta is not None and (meta!=observation['sources'].get(provenance.get('observer_id'))
                            or (meta.get('coordinate_space')=='window_client' and meta.get('window_hwnd')!=identity['window_hwnd'])):
                        return reject('NAVIGATION_ENTITY_LINEAGE_MISMATCH')
            try:
                expiry = float(record['expires_at_monotonic']) * 1000
                if not math.isfinite(expiry) or expiry <= 0:
                    return reject('NAVIGATION_ENTITY_TIME_UNKNOWN')
                if float(now_ms) > expiry:
                    return reject('NAVIGATION_ENTITY_EVIDENCE_EXPIRED')
                if context_use == "control" and record.get("observed_at_monotonic") is not None:
                    obs_ms = float(record["observed_at_monotonic"]) * 1000.0
                    if not independent and frame.get("captured_at_monotonic") is not None:
                        cap_ms = float(frame["captured_at_monotonic"]) * 1000.0
                        if math.isfinite(cap_ms) and cap_ms > 0.0:
                            obs_ms = min(obs_ms, cap_ms)
                    if math.isfinite(obs_ms) and obs_ms > 0.0 and (float(now_ms) - obs_ms) > CONTROL_NAVIGATION_MAX_SCENE_AGE_MS:
                        return reject('NAVIGATION_ENTITY_EVIDENCE_EXPIRED')
            except (KeyError, ValueError, TypeError):
                return reject('NAVIGATION_ENTITY_TIME_UNKNOWN')
        identity[role + '_track_id'] = entity['track_id']
        result[role] = {'track_id': entity['track_id'], 'entity_id': entity['entity_id'],
                        'position': dict(point), 'evidence_ids': list(evidence_ids)}
    if expected_identity is not None and json.dumps(identity, sort_keys=True) != json.dumps(expected_identity, sort_keys=True):
        return reject('NAVIGATION_TASK_IDENTITY_CHANGED')
    if missing_player_frames:
        # Identity-only proof for an existing hold. No player position or issue admission.
        result['occluded_player_frames'] = missing_player_frames
        return reject('NAVIGATION_PLAYER_OCCLUDED_TARGET_CURRENT')
    result.update(ok=True, reason='NAVIGATION_CURRENT_WORLD_REFERENCE_ENTITIES' if reference else 'NAVIGATION_CURRENT_SAME_FRAME_ENTITIES', identity=deepcopy(identity))
    if reference:
        result.update(coordinate_reference=deepcopy(reference), synchronized_with_capture=False)
    return result


def navigation_arrival_target_disappeared(before, after, *, now_ms, expected_identity, require_scene_context=False):
    """Qualify the selected track's absence using a complete current observation."""
    target_track = expected_identity['target_track_id']
    if any(entity.get('track_id') == target_track for entity in after.get('entities', ())):
        return False
    current = inspect_navigation_scene(after, now_ms=now_ms, require_target_entity=False,
                                       require_scene_context=require_scene_context)
    if not current['ok'] or current['identity'] != {key: value for key, value in expected_identity.items()
                                                     if key != 'target_track_id'}:
        return False
    target = next(entity for entity in before['entities'] if entity.get('track_id') == target_track)
    observers = set(target.get('source_observer_ids', ()))
    coverage = {row['observer_id'] for row in after['perception'].get('entity_observation_coverage', {}).get('records', ())
                if row['component_extraction_complete'] and (row['matched'] or row['authoritative_absence'])}
    return bool(observers and observers <= coverage)


def inspect_navigation_reacquisition(scene, *, now_ms, expected_identity, require_scene_context=False):
    """Retained identity may permit waiting only. It never admits input/coordinates."""
    result = {'wait_allowed': False, 'input_authority': False}
    current = inspect_navigation_scene(scene, now_ms=now_ms, expected_identity=expected_identity,
                                      require_scene_context=require_scene_context)
    result['reason'] = current['reason']
    if not expected_identity or current['reason'] not in {
        'NAVIGATION_PLAYER_MISSING', 'NAVIGATION_TARGET_MISSING',
        'NAVIGATION_PLAYER_NOT_CURRENT_TRACK', 'NAVIGATION_TARGET_NOT_CURRENT_TRACK'}:
        return result
    temporal = scene['perception']['temporal_scene_state']
    identity = _source_navigation_identity(scene, temporal['source_identity'])
    retained = {t['track_id'] for t in temporal.get('temporarily_lost_tracks', [])}
    missing = False
    for role in ('player', 'target'):
        entity_role = scene.get('navigation', {}).get('target_entity_role', 'target') if role == 'target' else role
        entities = [e for e in scene.get('entities', []) if e.get('role') == entity_role]
        selection = temporal.get('role_selections', {}).get(entity_role, {})
        track = expected_identity[role + '_track_id']
        current_entity = project_selected_role_entity(entities, entity_role, selection)
        direction = selection.get('direction')
        if role == 'target' and direction in CARDINAL_TARGET_DIRECTIONS:
            player_position = scene['player']['position']
            entities = _directional_scene_targets(entities, player_position, entity_role, selection)
        if (
            role == 'target' and not entities and not selection.get('visible')
            and selection.get('track_id') in (None, '', track) and track not in retained
            and dict(identity, target_track_id=track) == expected_identity
        ):
            result.update(reason='NAVIGATION_REACQUISITION_IDENTITY_LOST', target_disappeared=True)
            return result
        if selection.get('track_id') != track or (selection.get('visible') and current_entity is None):
            result['reason'] = 'NAVIGATION_REACQUISITION_IDENTITY_LOST'
            return result
        identity[role + '_track_id'] = track
        if not selection.get('visible'):
            if track not in retained or selection.get('continuity') != 'temporarily_lost':
                result['reason'] = 'NAVIGATION_REACQUISITION_IDENTITY_LOST'
                return result
            missing = True
    if json.dumps(identity, sort_keys=True) != json.dumps(expected_identity, sort_keys=True):
        result['reason'] = 'NAVIGATION_TASK_IDENTITY_CHANGED'
        return result
    result.update(wait_allowed=missing, reason='NAVIGATION_REACQUISITION_IDENTITY_RETAINED')
    return result


def _visual_identity(scene, entity):
    # Accepted records are the common evidence owner. Color entities need not
    # duplicate YOLO-specific source provenance in their SceneState projection.
    values = [p['visual_identity'] for r in scene.get('perception', {}).get('resolved_evidence', [])
              if r.get('status') == 'accepted' and r['evidence_id'] in entity.get('evidence_ids', [])
              for p in r.get('source_provenance', []) if p.get('visual_identity')]
    return values[0] if len(values) == 1 else None


def inspect_action_identity_reacquisition(before, scene, *, receipt, control_profile,
        expected_identity, confirmations=(), now_ms, require_scene_context=False):
    """Certify a track migration from issued/released action AND fresh visuals.

    This proof is scoped to one Controller invocation and its exact receipt.
    Insufficient appearance/visibility permits observation only. No old position
    or predicted coordinate is returned as movement authority.
    """
    result = dict(wait_allowed=False, confirmed=False, reason='NAVIGATION_IDENTITY_EVIDENCE_REQUIRED',
                  input_authority=False, physical_causality_proven=False)
    def reject(reason, wait=False):
        result.update(reason=reason, wait_allowed=wait)
        return result
    profile = before.get('perception', {}).get('temporal_scene_state', {}).get('diagnostics', {}).get('profile', {})
    policy = profile.get('identity_reacquisition', {})
    if not policy.get('enabled'):
        return reject('NAVIGATION_IDENTITY_REACQUISITION_DISABLED')
    payload = receipt.get('payload', {})
    semantic = payload.get('semantic_action_result', {})
    causal = semantic.get('causal_verification', {})
    inputs = payload.get('input_receipts', [])
    downs = [r for r in inputs if r.get('phase', '').endswith('key_down')]
    ups = [r for r in inputs if r.get('phase', '').endswith('key_up')]
    if (payload.get('input_clean') is not True or semantic.get('input_ok') is not True or not downs
            or any(r.get('ok') is not True for r in inputs)
            or sorted(r.get('physical_key') for r in downs) != sorted(r.get('physical_key') for r in ups)
            or causal.get('action_id') != receipt.get('dispatch_id')
            or semantic.get('before_scene', {}).get('frame_id') != before.get('frame_id')):
        return reject('NAVIGATION_IDENTITY_ACTION_NOT_ISSUED_AND_RELEASED')
    concurrent = payload.get('concurrent_action_result')
    if concurrent is not None and concurrent.get('verification_ok') is not True:
        return reject('NAVIGATION_IDENTITY_CONCURRENT_EFFECT_UNVERIFIED')
    if not causal.get('run_id') or any(r.get('input_result', {}).get('metadata', {}).get('run_id') != causal['run_id'] for r in inputs):
        return reject('NAVIGATION_IDENTITY_ACTION_RUN_MISMATCH')
    if (semantic['before_scene']['perception']['temporal_scene_state']['source_identity'] !=
            before['perception']['temporal_scene_state']['source_identity']):
        return reject('NAVIGATION_IDENTITY_ACTION_RUN_MISMATCH')
    actions = [r.get('semantic_action') for r in downs]
    relocation = False
    if (not ups[-1].get('input_result', {}).get('metadata', {}).get('input_ownership_clean')
            or any(r.get('input_result', {}).get('hwnd') != expected_identity['window_hwnd'] for r in inputs)):
        return reject('NAVIGATION_IDENTITY_INPUT_OWNERSHIP_OR_WINDOW_MISMATCH')
    for row, action in zip(downs, actions):
        binding = control_profile.resolve(action)
        if row.get('physical_key') != binding.binding:
            return reject('NAVIGATION_IDENTITY_ACTION_BINDING_MISMATCH')
        if binding.displacement_mode == 'relocation': relocation = True
        elif action not in {'move_left', 'move_right', 'move_up', 'move_down'}:
            return reject('NAVIGATION_IDENTITY_ACTION_NOT_DISPLACEMENT')
    old = inspect_navigation_scene(before, now_ms=causal['action_started_monotonic']*1000, expected_identity=expected_identity,
                                   require_scene_context=require_scene_context)
    if not old['ok']:
        return reject(old['reason'])
    if now_ms/1000-causal.get('action_started_monotonic', 0) > profile['max_retained_age_ms']/1000:
        return reject('NAVIGATION_IDENTITY_EVIDENCE_EXPIRED')
    current = inspect_navigation_scene(scene, now_ms=now_ms, require_scene_context=require_scene_context)
    if current['reason'] not in {'NAVIGATION_CURRENT_SAME_FRAME_ENTITIES',
            'NAVIGATION_PLAYER_MISSING', 'NAVIGATION_TARGET_MISSING',
            'NAVIGATION_PLAYER_NOT_CURRENT_TRACK', 'NAVIGATION_TARGET_NOT_CURRENT_TRACK'}:
        return reject(current['reason'])
    source = scene['perception']['temporal_scene_state']['source_identity']
    identity = _source_navigation_identity(scene, source)
    if any(identity.get(k) != v for k, v in expected_identity.items() if not k.endswith('_track_id')):
        return reject('NAVIGATION_TASK_IDENTITY_CHANGED')
    frame = scene['perception']['frame_manifest']
    end = max(r.get('dispatch_returned_monotonic', 0) for r in ups)
    if (str(scene.get('frame_id')) == str(before.get('frame_id'))
            or frame.get('captured_at_monotonic', 0) < end):
        return reject('NAVIGATION_IDENTITY_POST_ACTION_FRAME_REQUIRED', wait=True)
    if not current['ok']:
        return reject('NAVIGATION_IDENTITY_AWAITING_VISIBLE_EVIDENCE', wait=True)
    scores = {}
    for role in ('player', 'target'):
        entity_role = expected_identity.get('target_entity_role', 'target') if role == 'target' else role
        prior = [e for e in before['entities'] if e.get('role') == entity_role]
        candidates = [e for e in scene['entities'] if e.get('role') == entity_role]
        if len(prior) != 1 or len(candidates) != 1:
            return reject('NAVIGATION_IDENTITY_CANDIDATES_AMBIGUOUS')
        a, b = _visual_identity(before, prior[0]), _visual_identity(scene, candidates[0])
        if not a or not b:
            return reject('NAVIGATION_IDENTITY_APPEARANCE_UNAVAILABLE', wait=True)
        if a['evidence_id'] not in prior[0]['evidence_ids'] or b['evidence_id'] not in candidates[0]['evidence_ids'] or b['frame_id'] != str(scene['frame_id']):
            return reject('NAVIGATION_IDENTITY_APPEARANCE_LINEAGE_MISMATCH')
        if a['observer_ids'] != b['observer_ids'] or a['class_name'] != b['class_name']:
            return reject('NAVIGATION_IDENTITY_OBSERVER_OR_CLASS_CHANGED')
        scores[role] = visual_identity_similarity(a, b)
        if scores[role] is None or scores[role] < policy['minimum_similarity']:
            return reject('NAVIGATION_IDENTITY_APPEARANCE_MISMATCH', wait=True)
    changed_target = current['identity']['target_track_id'] != expected_identity['target_track_id']
    if changed_target:
        # Target migration is NOT inferred from a player's action. Only unique,
        # appearance-consistent entities sharing one image translation qualify.
        shifts = [(current[r]['position']['x']-old[r]['position']['x'],
                   current[r]['position']['y']-old[r]['position']['y']) for r in ('player', 'target')]
        if math.dist(shifts[0], shifts[1]) > 4:
            return reject('NAVIGATION_TARGET_IDENTITY_CHANGED')
    elif not relocation:
        direction = (int('move_right' in actions)-int('move_left' in actions),
                     int('move_down' in actions)-int('move_up' in actions))
        relative = tuple((current['player']['position'][axis]-current['target']['position'][axis])-
                         (old['player']['position'][axis]-old['target']['position'][axis]) for axis in ('x', 'y'))
        if sum(a*b for a, b in zip(direction, relative)) <= 0:
            return reject('NAVIGATION_IDENTITY_MOTION_NOT_CORROBORATED', wait=True)
    frames = [*confirmations, scene][-policy['confirmation_frames']:]
    consistent = len(frames) == policy['confirmation_frames']
    if consistent:
        timestamps = [s['perception']['frame_manifest']['captured_at_monotonic'] for s in frames]
        consistent = (len({str(s['frame_id']) for s in frames}) == len(frames)
            and all(b >= a for a, b in zip(timestamps, timestamps[1:])))
        for s in frames:
            check = inspect_navigation_scene(s, now_ms=now_ms, require_scene_context=require_scene_context)
            consistent = consistent and check['ok'] and check['identity'] == current['identity']
    result.update(appearance_similarity=scores, dispatch_id=receipt['dispatch_id'], run_id=causal['run_id'],
                  mode='relocation' if relocation else 'common_image_translation' if changed_target else 'movement',
                  candidate_identity=current['identity'], frame_id=scene['frame_id'])
    if not consistent:
        return reject('NAVIGATION_IDENTITY_CONFIRMATION_PENDING', wait=True)
    result.update(confirmed=True, wait_allowed=True, reason='NAVIGATION_ACTION_VISUAL_IDENTITY_CONFIRMED',
                  identity=current['identity'], previous_identity=deepcopy(expected_identity),
                  supporting_frames=[s['frame_id'] for s in frames])
    return result


def inspect_visual_motion(before, after):
    """Describe image evidence only; bbox deformation is not physical movement."""
    def box(scene):
        e = project_selected_role_entity(scene.get('entities', []), 'player',
            scene.get('perception', {}).get('temporal_scene_state', {}).get('role_selections', {}).get('player'))
        return _visual_identity(scene, e or {})
    a, b = box(before), box(after)
    if not a or not b:
        return dict(reason='VISUAL_MOTION_EVIDENCE_UNAVAILABLE', physical_causality_proven=False)
    a, b = a['bbox'], b['bbox']
    shift = math.hypot(b['x']-a['x'], b['y']-a['y'])
    deformation = math.hypot(b['width']-a['width'], b['height']-a['height'])
    return dict(reason='BBOX_DEFORMATION_ONLY' if deformation > 0 and shift <= deformation else 'IMAGE_TRANSLATION_OBSERVED',
                bbox_translation_px=shift, bbox_deformation_px=deformation, physical_causality_proven=False)
