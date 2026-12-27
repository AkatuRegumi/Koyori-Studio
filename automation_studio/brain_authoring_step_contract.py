"""Optional bounded BA/EBA editor-step proposal, never a Blueprint or execution ABI.

Paths, saved object identities, resources and persistence stay in the editor.
Both the existing provider worker and the parent validate this same grammar.
"""
from copy import deepcopy

SCHEMA = "brain_authoring_editor_step_v1"
MAX_EDITS = 16


def response_schema(projection):
    text = {"type": "string", "minLength": 1, "maxLength": 160}
    ref = {"type": "string", "pattern": "^(object_[0-9]+|new_[A-Za-z0-9_]+)$"}
    local = {"type": "string", "pattern": "^new_[A-Za-z0-9_]+$"}
    def enum(values):
        return {"type": "string", "enum": list(values) or ["__unavailable__"]}
    def op(name, **fields):
        fields = {"op": {"const": name}, **fields}
        return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}
    variants = [
        op("QUERY_NODES", authoring_ids={"type":"array","items":enum(n['authoring_id'] for n in projection['available_node_types']),
                                      "minItems":1,"maxItems":16,"uniqueItems":True}),
        op("INSERT_BLUEPRINT", local_ref=local, definition_ref=enum(d['ref'] for d in projection['definitions'])),
        op("EXTRACT_SUBBLUEPRINT", local_ref=local,
           selected_refs={"type": "array", "items": ref, "minItems": 1,
                          "maxItems": 16, "uniqueItems": True},
           module_id={"type": "string", "pattern": "^[A-Za-z_][A-Za-z0-9_]*$", "maxLength": 64},
           display_name=text),
        op("REMOVE_OBJECT", object_ref=ref),
        op("SET_ENTRY", object_ref=ref),
        op("REUSE_EQUIVALENT_RESOURCES"),
        op("REBIND_POLICY", target_ref=enum(r['ref'] for r in projection['resources']),
           remove_refs={"type": "array", "items": enum(r['ref'] for r in projection['resources']), "minItems": 1, "maxItems": 16, "uniqueItems": True},
           consumers={"type": "array", "items": ref, "minItems": 1, "maxItems": 256, "uniqueItems": True}),
    ]
    # A Brain can select only an existing, editor-scoped mapping resource.
    # The editor resolves its opaque ref into a normal typed resource edge.
    control_refs = [
        r['ref'] for r in projection['resources']
        if r['type'] == 'game_control_profile' and r.get('declaration_only') is True
    ]
    if control_refs:
        variants.append(op('BIND_GAME_CONTROL_PROFILE',
            resource_ref=enum(control_refs), dst_ref=ref))
    # Use the current Blueprint's GameControlProfile declarations as the
    # model-facing fixed-action vocabulary. Per-node resource binding is still
    # verified by the canonical compiler, even if profiles have disjoint sets.
    declared_actions = sorted({
        action['action_id']
        for resource in projection['resources']
        if resource['type'] == 'game_control_profile' and resource.get('declaration_only') is True
        for action in resource['declared_semantic_actions']
    })
    def value_schema(param, *, fixed_action=False):
        value={'type':param['value_contract']['accepted_json_types']}
        if 'choices' in param:value['enum']=[*param['choices'],None]
        if fixed_action and declared_actions:
            value['enum']=declared_actions
        if param.get('min_value') is not None:value['minimum']=param['min_value']
        if param.get('max_value') is not None:value['maximum']=param['max_value']
        return value
    # Bind operation, object and parameter together during generation. A generic
    # SET_PARAM string used to admit e.g. a log parameter against the Start node.
    # Parent validation is still mandatory and semantic correctness is separate.
    for node in projection['nodes']:
        action_owner = node['authoring_id'] == 'controller.bounded_verified_action_task'
        properties={p['name']:value_schema(
            p, fixed_action=action_owner and p['name']=='semantic_action'
        ) for p in node['params']}
        variants.append(op('ADD_NODE',local_ref=local,authoring_id={'const':node['authoring_id']},
            params={'type':'object','properties':properties,'additionalProperties':False}))
        for obj in projection['objects']:
            if obj.get('authoring_id')==node['authoring_id']:
                for param in node['params']:
                    variants.append(op('SET_PARAM',object_ref={'const':obj['ref']},parameter={'const':param['name']},
                        value=value_schema(param, fixed_action=action_owner and param['name']=='semantic_action')))
    for name in ("CONNECT", "DISCONNECT"):
        ports=[p for obj in projection['objects'] for p in obj['ports']]
        ports += [{'id':p['port_id'],'kind':p['connection_role'],'direction':p['direction']}
                  for node in projection['nodes'] for p in node['ports'] if p['connectable']]
        ports += [p for definition in projection['definitions'] for p in definition['ports']]
        for kind in ('exec','data','resource'):
            outputs=sorted({p['id'] for p in ports if p['kind']==kind and p['direction']=='output'})
            inputs=sorted({p['id'] for p in ports if p['kind']==kind and p['direction']=='input'})
            if outputs and inputs:
                variants.append(op(name,kind={'const':kind},src_ref=ref,src_port=enum(outputs),dst_ref=ref,dst_port=enum(inputs)))
    return {"type": "object", "properties": {
        "schema": {"const": SCHEMA}, "revision": {"const": projection['revision']},
        "status": enum(['PROPOSE', 'CLARIFY', 'NO_CHANGE']),
        "summary": {"type": "string", "minLength": 1, "maxLength": 1200},
        "edits": {"type": "array", "maxItems": MAX_EDITS, "items": {"oneOf": variants}},
    }, "required": ['schema', 'revision', 'status', 'summary', 'edits'], "additionalProperties": False}


def validate_response(candidate, schema):
    from jsonschema import Draft202012Validator
    errors = list(Draft202012Validator(schema).iter_errors(candidate))
    if errors:
        # Error paths/categories only: never copy model output or private values.
        raise ValueError("NLBA_RESPONSE_INVALID:" + str(list(errors[0].absolute_path)) + ':' + errors[0].validator)
    if candidate['status'] == 'PROPOSE' and not candidate['edits']:
        raise ValueError('NLBA_EMPTY_PROPOSAL')
    if candidate['status'] != 'PROPOSE' and candidate['edits']:
        raise ValueError('NLBA_CLARIFICATION_CANNOT_EDIT')
    return deepcopy(candidate)
