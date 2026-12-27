"""Lower saved scene-entity cards to the existing perception profile at compile time."""
from pathlib import Path

SCENE_ENTITY_ROLES = ("player", "enemy", "boss", "door", "loot", "interactable")
SCENE_ENTITY_SCHEMA = "scene_entity_v0_1"
SCENE_ENTITY_TEMPLATE_MATCH_MODES = ("sqdiff_normed", "outlined_text_ccoeff", "ccoeff_normed")


def scene_entity_observer(project, resource, *, root, space, model_registry=None):
    """Resolve one authored card into the existing observer definition without planning a run."""
    from automation_studio.io_transport_resources import project_resource_by_id
    from automation_studio.model_resource_registry import ModelResourceRegistry

    value = resource.value
    identity = value["entity_id"]
    binding = None
    kind = value["source_kind"]
    match kind:
        case "color":
            observer_type = "rgb_color_region"
            options = {
                "target_rgb": [int(value.get(key, default)) for key, default in
                               zip(("red", "green", "blue"), (235, 40, 210))],
                "tolerance": int(value.get("tolerance", 12)),
                "min_pixels": int(value.get("min_pixels", 8)),
            }
        case "template":
            observer_type = "rgb_patch_template"
            template = project_resource_by_id(project, value["template_image"])
            path = (root / str(template.value.get("path", ""))).resolve()
            if path.suffix.lower() != ".png" or not path.is_file():
                raise ValueError(f"{resource.id}: template_image must refer to an existing PNG")
            options = {
                "template_path": str(path),
                "minimum_similarity": float(value.get("confidence", .95)),
                "template_match_mode": value.get("template_match_mode", SCENE_ENTITY_TEMPLATE_MATCH_MODES[0]),
            }
        case "yolo":
            observer_type = "yolo_detect"
            yolo = project_resource_by_id(project, value["yolo_model"])
            model_ref = str(yolo.value.get("model_resource_id", "") or "")
            if not model_ref and yolo.value.get("path"):
                model_path = (root / yolo.value["path"]).resolve()
                matching = [
                    saved.value["model_resource_id"] for saved in project.resources
                    if saved.resource_type == "model_resource"
                    and (saved.value.get("artifact_descriptor") or {}).get("kind") == "yolo_local_artifact_v0_1"
                    and (root / str(saved.value["artifact_descriptor"].get("path", ""))).resolve() == model_path
                ]
                if len(matching) != 1:
                    raise ValueError(f"{resource.id}: saved YOLO weights must match one registered ModelResource")
                model_ref = matching[0]
            registry = model_registry if model_registry is not None else ModelResourceRegistry.from_project(project)
            model = registry.resolve(model_ref or yolo.id)
            labels = list(yolo.value.get("labels", []))
            if labels.count(value["label"]) != 1:
                raise ValueError(f"YOLO_STATIC_CLASS_NOT_DECLARED: {resource.id}: label {value['label']!r} does not identify a unique class")
            class_id = labels.index(value["label"])
            options = {"class_filter": [class_id], "confidence_threshold": float(value.get("confidence", .95))}
            binding = {"observer_id": identity, "model_resource_id": model.model_resource_id,
                       "model_role": model.model_role, "scope": dict(model.scope)}
    if value.get("roi"):
        region = project_resource_by_id(project, value["roi"]).value
        region_space = region.get("coordinate_space") or region.get("space")
        if region_space not in {space, "capture", "window" if space == "window_client" else space}:
            raise ValueError(f"{resource.id}: ROI must use the scene or capture coordinate space")
        options["search_region"] = {
            "x": int(region["x"]), "y": int(region["y"]),
            "width": int(region.get("width", region.get("w", 0))),
            "height": int(region.get("height", region.get("h", 0))),
        }
        options["search_region_space"] = region_space
        if options["search_region"]["width"] <= 0 or options["search_region"]["height"] <= 0:
            raise ValueError(f"{resource.id}: search ROI requires positive dimensions")
    options["multi_instance"] = bool(value.get("multi_instance", True))
    if kind == "color" and not options["multi_instance"]:
        options.update(multi_instance=True, scene_entity_single=True)
    return {
        "observer_id": identity, "observer_type": observer_type, "params": options,
        "activation_scope": str(value.get("activation_scope", "") or ""),
        "output": {"kind": "entity_position", "entity_role": value["entity_role"], "entity_id": identity,
                   "position_anchor": value["anchor"], "position_offset_x": float(value.get("offset_x", 0)),
                   "position_offset_y": float(value.get("offset_y", 0))},
    }, binding


def lower_scene_entity_profile(project, node_id, params, source_path, *, resources, model_registry):
    """Build the authored observers and bindings before checking model approval."""
    from automation_studio.io_transport_resources import project_resource_by_id

    payload = dict(params.get("perception_profile") or {})
    if payload.get("observation_mode") == "frame_probe_only":
        raise ValueError(f"{node_id}: scene entities require observer_scene")
    capture = project_resource_by_id(project, params.get("capture_source_id", ""))
    space = payload.setdefault("coordinate_space", (capture.value.get("coordinate_space") if capture else None) or "window_client")
    observers = list(payload.get("observers", []))
    bindings = list(payload.get("model_bindings", []))
    single = payload.pop("model_binding", {})
    if single:
        [observer] = [item for item in observers if item.get("enabled", True)
                      and item["observer_type"] in {"yolo_detect", "approved_rgb_linear_classifier"}]
        bindings = [{"observer_id": observer["observer_id"], **single}]
    temporal = dict(params.get("temporal_scene_profile") or {})
    tolerances = dict(temporal.get("entity_loss_tolerance_frames") or {})
    root = Path(source_path).resolve().parent if source_path else Path.cwd()
    for resource in sorted(resources, key=lambda item: item.id):
        value = resource.value
        identity = value["entity_id"]
        if identity in tolerances:
            raise ValueError(f"{node_id}: duplicate scene entity identity {identity!r}")
        tolerances[identity] = int(value.get("loss_tolerance_frames", 4))
        observer, binding = scene_entity_observer(
            project, resource, root=root, space=space, model_registry=model_registry,
        )
        observers.append(observer)
        if binding is not None:
            bindings.append(binding)
    payload.update(observers=observers, model_bindings=bindings)
    return payload, dict(temporal, enabled=True, entity_loss_tolerance_frames=tolerances)


def compile_scene_entity_profiles(project, node_id, params, source_path, *, resources=None):
    from automation_studio.io_transport_resources import bound_project_resources
    from automation_studio.model_resource_registry import ModelResourceRegistry, compile_observer_profile

    if resources is None:
        resources = bound_project_resources(
            project, node_id=node_id, port_name="scene_entities", expected_resource_type="scene_entity",
        )
    if not resources:
        return
    model_registry = ModelResourceRegistry.from_project(project)
    payload, temporal = lower_scene_entity_profile(
        project, node_id, params, source_path, resources=resources, model_registry=model_registry,
    )
    resolved = compile_observer_profile(payload, str(payload.get("profile_id") or node_id), model_registry)
    params["perception_profile"] = resolved.profile.to_dict()
    params["compiled_model_binding"] = dict(resolved.compiled_model_binding)
    params["compiled_model_bindings"] = list(resolved.compiled_model_bindings)
    params["temporal_scene_profile"] = temporal
    params["compiled_scene_entities"] = True
